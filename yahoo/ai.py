"""Talks to the AI providers and drives the tool-calling loop.

Fallback rule: a slow or failed provider is replaced by the next one only while nothing
has been changed on the server yet, so no action can ever run twice.
"""

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field

import aiohttp

from . import config

log = logging.getLogger("yahoo.ai")


class ProviderError(Exception):
    def __init__(self, message: str, cooldown: float = 0):
        super().__init__(message)
        self.cooldown = cooldown


class AllProvidersFailed(Exception):
    pass


@dataclass
class Call:
    id: str
    name: str
    args: dict | None       # None = the model sent broken JSON


@dataclass
class Step:
    text: str
    calls: list[Call] = field(default_factory=list)


def cooldown_for(status: int, retry_after: str | None = None) -> float:
    if status == 429:
        try:
            return min(max(float(retry_after), 1), 3600)
        except (TypeError, ValueError):
            return 120
    if status in (401, 402, 403, 404):
        return 900          # bad key or model: no point hammering it
    if status >= 500:
        return 5
    return 0


def without_images(content, vision: bool):
    """Internal content is a string or a list of text/image parts."""
    if vision or isinstance(content, str):
        return content
    text = " ".join(p["text"] for p in content if p["type"] == "text")
    return f"{text}\n[they attached an image, but you can't see it right now]".strip()


def parse_args(raw) -> dict | None:
    try:
        args = json.loads(raw or "{}") if isinstance(raw, str) or raw is None else raw
    except json.JSONDecodeError:
        return None
    return args if isinstance(args, dict) else None


class OpenAIChat:
    """One conversation with an OpenAI-compatible provider."""

    def __init__(self, http, provider, system, messages, tools):
        self.http, self.provider = http, provider
        self.messages = [{"role": "system", "content": system}]
        for m in messages:
            content = without_images(m["content"], provider.vision)
            if isinstance(content, list):
                content = [
                    p if p["type"] == "text" else
                    {"type": "image_url", "image_url": {"url": f"data:{p['media_type']};base64,{p['data']}"}}
                    for p in content
                ]
            self.messages.append({"role": m["role"], "content": content})
        self.tools = [{"type": "function", "function": t} for t in tools]

    async def step(self) -> Step:
        body = {"model": self.provider.model, "messages": self.messages, "max_tokens": config.MAX_TOKENS}
        if self.tools:
            body["tools"] = self.tools
        try:
            async with self.http.post(
                f"{self.provider.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.provider.key}"},
                json=body,
            ) as resp:
                if resp.status != 200:
                    detail = (await resp.text())[:300]
                    raise ProviderError(f"HTTP {resp.status}: {detail}",
                                        cooldown_for(resp.status, resp.headers.get("Retry-After")))
                data = await resp.json()
        except aiohttp.ClientError as e:
            raise ProviderError(f"connection problem: {type(e).__name__}", 15) from e
        except ValueError as e:
            raise ProviderError("the reply wasn't JSON", 5) from e

        try:
            choice = data["choices"][0]
            msg = choice["message"]
            said = msg.get("content") or ""
            if isinstance(said, list):          # some send the text in parts
                said = "".join(part.get("text") or "" for part in said)
            raw_calls = msg.get("tool_calls") or []
            calls = [Call(c.get("id") or "", c["function"]["name"], parse_args(c["function"].get("arguments")))
                     for c in raw_calls]
        except (KeyError, IndexError, TypeError, AttributeError) as e:
            raise ProviderError(f"unexpected response shape: {str(data)[:200]}") from e
        if calls and choice.get("finish_reason") == "length":
            raise ProviderError("reply was cut off in the middle of a tool call")
        if calls:
            # Tool calls go back untouched: Gemini hides a required signature in them.
            self.messages.append({"role": "assistant", "content": said, "tool_calls": raw_calls})
        return Step(said.replace("\u200b", "").strip(), calls)      # some "say" one invisible character

    def add_results(self, results: list[tuple[Call, str]]):
        for call, output in results:
            self.messages.append({"role": "tool", "tool_call_id": call.id, "content": output})


class Brain:
    def __init__(self, providers=None):
        self.providers = [p for p in (config.PROVIDERS if providers is None else providers) if p.key]
        self.ready_at: dict[str, float] = {}
        self.slow_until: dict[str, float] = {}
        self.http: aiohttp.ClientSession | None = None

    async def start(self):
        self.http = aiohttp.ClientSession()

    async def close(self):
        if self.http:
            await self.http.close()

    def open_chat(self, provider, system, messages, tools):
        return OpenAIChat(self.http, provider, system, messages, tools)

    async def run(self, system: str, messages: list[dict], runner=None) -> str:
        """Returns the AI's final words. `runner` (a ToolRunner) makes tools available."""
        usable = [p for p in self.providers if p.commands or not runner]
        for attempt in range(3):
            if attempt:         # all of them failed: wait only if one is back within seconds
                wait = min((self.ready_at.get(p.name, 0) for p in usable), default=float("inf")) - time.monotonic()
                if wait > config.RETRY_WAIT:
                    break
                await asyncio.sleep(max(wait, 0) + 0.05)     # sleep can end a moment early
            reply = await self._first_answer(usable, system, messages, runner)
            if reply is not None:
                return reply
        raise AllProvidersFailed

    async def _first_answer(self, usable, system, messages, runner) -> str | None:
        """Asks the next AI when one fails, and also when one is slow: free ones sometimes go silent for a minute.
        The first to answer gets the job. Until then none of them can do anything, so nothing happens twice."""
        now, pictures = time.monotonic(), any(not isinstance(m["content"], str) for m in messages)
        line = [p for p in usable if now >= self.ready_at.get(p.name, 0)]
        line.sort(key=lambda p: (pictures and not p.vision, now < self.slow_until.get(p.name, 0)))
        running = {}
        try:
            while line or running:
                # One that can't see the picture is only asked once the others have failed
                if line and (not running or not pictures or line[0].vision):
                    p = line.pop(0)
                    chat = self.open_chat(p, system, messages, runner.schemas if runner else [])
                    task = asyncio.create_task(asyncio.wait_for(chat.step(), config.STEP_TIMEOUT))
                    task.add_done_callback(lambda t: t.cancelled() or t.exception())    # nobody looks at a loser's error
                    running[task] = p, chat, time.monotonic()
                done, _ = await asyncio.wait(running, timeout=config.SLOW_AFTER if line else None,
                                             return_when=asyncio.FIRST_COMPLETED)
                if not done:
                    continue
                task = done.pop()
                p, chat, started = running.pop(task)
                try:
                    step = task.result()
                    for other, (late, _, since) in running.items():
                        other.cancel()
                        if since < started:
                            self.slow_until[late.name] = time.monotonic() + config.SLOW_BREAK
                            log.info("%s is slow, %s answered first", late.name, p.name)
                    running.clear()
                    return await self._converse(chat, step, runner, alone=not line)
                except (ProviderError, asyncio.TimeoutError) as e:
                    wait = e.cooldown if isinstance(e, ProviderError) else 15
                    self.ready_at[p.name] = time.monotonic() + wait
                    log.warning("%s failed (%s), resting it for %ds", p.name, str(e) or "timed out", wait)
                    if runner and runner.touched:
                        return f"{runner.said} lost my train of thought halfway, so check if anything's left to do.".strip()
        finally:
            for task in running:
                task.cancel()
        return None

    async def _converse(self, chat, step, runner, alone) -> str:
        for n in range(config.MAX_STEPS):
            if n:
                step = await self._next_step(chat, runner, alone)
            if not step.calls or not runner:
                if not step.text and not (runner and runner.touched):
                    raise ProviderError("empty reply")
                # Pointing this out made one AI act on plain chatting too, so another one gets a fresh look instead
                if runner and not n and not alone and runner.only_claimed(step.text):
                    raise ProviderError("only claimed to have done it", 0)
                return step.text or runner.said
            said, results = runner.wrap_up([(c, await runner.call(c.name, c.args)) for c in step.calls])
            if said:
                return said
            chat.add_results(results)
        return "that's a lot of steps, so i stopped there. tell me what's left."

    async def _next_step(self, chat, runner, alone) -> Step:
        """One more reply from the same AI. Once a command has changed something we can't switch any more,
        so silence, short hiccups and rate limits are waited out instead of leaving the job half done."""
        limits = [config.ASK_AGAIN_AFTER, config.ASK_AGAIN_AFTER, config.STEP_TIMEOUT]
        while True:
            try:
                # Only the AI call is timed; tools may wait for someone to press confirm.
                return await asyncio.wait_for(chat.step(), limits.pop(0))
            except (ProviderError, asyncio.TimeoutError) as e:
                silent = isinstance(e, asyncio.TimeoutError)
                wait = 0 if silent else e.cooldown
                if not limits or wait > config.MAX_WAIT or not (runner.touched or silent and alone):
                    raise
                log.info("mid-command hiccup (%s), retrying in %ds", str(e) or "timed out", wait)
                await asyncio.sleep(wait)
