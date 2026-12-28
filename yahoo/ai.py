"""Talks to the AI providers and drives the tool-calling loop.

Fallback rule: a failed provider is replaced by the next one only while nothing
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
        return Step(said.strip(), calls)

    def add_results(self, results: list[tuple[Call, str]]):
        for call, output in results:
            self.messages.append({"role": "tool", "tool_call_id": call.id, "content": output})


class Brain:
    def __init__(self, providers=None):
        self.providers = [p for p in (config.PROVIDERS if providers is None else providers) if p.key]
        self.ready_at: dict[str, float] = {}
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
        ready = [p for p in usable if time.monotonic() >= self.ready_at.get(p.name, 0)]
        for p in ready:
            limit = config.STEP_TIMEOUT if p is ready[-1] else config.QUICK_TIMEOUT
            try:
                return await self._converse(p, system, messages, runner, limit)
            except (ProviderError, asyncio.TimeoutError) as e:
                wait = e.cooldown if isinstance(e, ProviderError) else 15
                self.ready_at[p.name] = time.monotonic() + wait
                log.warning("%s failed (%s), resting it for %ds", p.name, str(e) or "timed out", wait)
                if runner and runner.touched:
                    return "lost my train of thought halfway, so check if anything's left to do."
        return None

    async def _converse(self, provider, system, messages, runner, limit) -> str:
        chat = self.open_chat(provider, system, messages, runner.schemas if runner else [])
        for _ in range(config.MAX_STEPS):
            step = await self._step(chat, runner, limit)
            if not step.calls or not runner:
                if not step.text and not (runner and runner.touched):
                    raise ProviderError("empty reply")
                return step.text
            chat.add_results([(c, await runner.call(c.name, c.args)) for c in step.calls])
        return "that's a lot of steps, so i stopped there. tell me what's left."

    async def _step(self, chat, runner, limit) -> Step:
        """One AI reply. Once a command has changed something we can't switch provider any more,
        so short hiccups and rate limits are waited out instead of leaving the job half done."""
        for attempt in range(3):
            try:
                # Only the AI call is timed; tools may wait for someone to press confirm.
                return await asyncio.wait_for(
                    chat.step(), config.STEP_TIMEOUT if runner and runner.touched else limit)
            except (ProviderError, asyncio.TimeoutError) as e:
                wait = e.cooldown if isinstance(e, ProviderError) else 1
                if attempt == 2 or not (runner and runner.touched) or wait > config.MAX_WAIT:
                    raise
                log.info("mid-command hiccup (%s), retrying in %ds", str(e) or "timed out", wait)
                await asyncio.sleep(wait)
