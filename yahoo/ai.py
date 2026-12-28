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
import anthropic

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

        try:
            choice = data["choices"][0]
            msg = choice["message"]
        except (KeyError, IndexError, TypeError) as e:
            raise ProviderError("unexpected response shape") from e

        raw_calls = msg.get("tool_calls") or []
        if raw_calls and choice.get("finish_reason") == "length":
            raise ProviderError("reply was cut off in the middle of a tool call")

        calls = []
        for c in raw_calls:
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = None
            calls.append(Call(c.get("id") or "", c["function"]["name"],
                              args if isinstance(args, dict) else None))
        if calls:
            # Tool calls go back untouched: Gemini hides a required signature in them.
            self.messages.append({"role": "assistant", "content": msg.get("content") or "",
                                  "tool_calls": raw_calls})
        return Step((msg.get("content") or "").strip(), calls)

    def add_results(self, results: list[tuple[Call, str]]):
        for call, output in results:
            self.messages.append({"role": "tool", "tool_call_id": call.id, "content": output})


class ClaudeChat:
    """One conversation with Claude through the official SDK."""

    def __init__(self, client, provider, system, messages, tools):
        self.client, self.provider, self.system = client, provider, system
        self.messages = []
        for m in messages:
            content = without_images(m["content"], provider.vision)
            if isinstance(content, list):
                content = [
                    p if p["type"] == "text" else
                    {"type": "image", "source": {"type": "base64", "media_type": p["media_type"],
                                                 "data": p["data"]}}
                    for p in content
                ]
            self.messages.append({"role": m["role"], "content": content})
        self.tools = [{"name": t["name"], "description": t["description"],
                       "input_schema": t["parameters"]} for t in tools]

    async def step(self) -> Step:
        extra = {"tools": self.tools} if self.tools else {}
        try:
            reply = await self.client.messages.create(
                model=self.provider.model, max_tokens=config.MAX_TOKENS, system=self.system,
                messages=self.messages, output_config={"effort": "low"}, **extra,
            )
        except anthropic.APIStatusError as e:
            raise ProviderError(f"HTTP {e.status_code}: {e.message[:300]}",
                                cooldown_for(e.status_code, e.response.headers.get("retry-after"))) from e
        except anthropic.APIConnectionError as e:
            raise ProviderError("connection problem", 15) from e

        if reply.stop_reason == "refusal":
            raise ProviderError("declined to answer")
        text = "".join(b.text for b in reply.content if b.type == "text").strip()
        calls = [Call(b.id, b.name, b.input if isinstance(b.input, dict) else None)
                 for b in reply.content if b.type == "tool_use"]
        if calls and reply.stop_reason != "tool_use":
            raise ProviderError("reply was cut off in the middle of a tool call")
        if calls:
            self.messages.append({"role": "assistant", "content": reply.content})
        return Step(text, calls)

    def add_results(self, results: list[tuple[Call, str]]):
        self.messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": call.id, "content": output}
            for call, output in results
        ]})


class Brain:
    def __init__(self, providers=None):
        self.providers = [p for p in (config.PROVIDERS if providers is None else providers) if p.key]
        self.ready_at: dict[str, float] = {}
        self.http: aiohttp.ClientSession | None = None
        self.claude: anthropic.AsyncAnthropic | None = None

    async def start(self):
        self.http = aiohttp.ClientSession()
        for p in self.providers:
            if not p.base_url:
                self.claude = anthropic.AsyncAnthropic(api_key=p.key, max_retries=0)

    async def close(self):
        if self.http:
            await self.http.close()
        if self.claude:
            await self.claude.close()

    def open_chat(self, provider, system, messages, tools):
        if provider.base_url:
            return OpenAIChat(self.http, provider, system, messages, tools)
        return ClaudeChat(self.claude, provider, system, messages, tools)

    async def run(self, system: str, messages: list[dict], runner=None) -> str:
        """Returns the AI's final words. `runner` (a ToolRunner) makes tools available."""
        for p in self.providers:
            if (runner and not p.commands) or time.monotonic() < self.ready_at.get(p.name, 0):
                continue
            try:
                return await self._converse(p, system, messages, runner)
            except (ProviderError, asyncio.TimeoutError) as e:
                wait = e.cooldown if isinstance(e, ProviderError) else 15
                self.ready_at[p.name] = time.monotonic() + wait
                log.warning("%s failed (%s), resting it for %ds", p.name, e or "timed out", wait)
                if runner and runner.touched:
                    return "lost my train of thought halfway, so check if anything's left to do."
        raise AllProvidersFailed

    async def _converse(self, provider, system, messages, runner) -> str:
        chat = self.open_chat(provider, system, messages, runner.schemas if runner else [])
        for _ in range(config.MAX_STEPS):
            step = await self._step(chat, runner)
            if not step.calls or not runner:
                if not step.text and not (runner and runner.touched):
                    raise ProviderError("empty reply")
                return step.text
            chat.add_results([(c, await runner.call(c.name, c.args)) for c in step.calls])
        return "that's a lot of steps, so i stopped there. tell me what's left."

    async def _step(self, chat, runner) -> Step:
        """One AI reply. Once a command has changed something we can't switch provider any more,
        so short hiccups and rate limits are waited out instead of leaving the job half done."""
        for attempt in range(3):
            try:
                # Only the AI call is timed; tools may wait for someone to press confirm.
                return await asyncio.wait_for(chat.step(), config.STEP_TIMEOUT)
            except (ProviderError, asyncio.TimeoutError) as e:
                wait = e.cooldown if isinstance(e, ProviderError) else 1
                if attempt == 2 or not (runner and runner.touched) or wait > config.MAX_WAIT:
                    raise
                log.info("mid-command hiccup (%s), retrying in %ds", e or "timed out", wait)
                await asyncio.sleep(wait)
