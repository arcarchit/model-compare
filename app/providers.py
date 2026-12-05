"""Model clients.

`DOInferenceClient` talks to DigitalOcean Inference, which is OpenAI-compatible
(POST /v1/chat/completions, GET /v1/models, bearer model access key), so we use
the OpenAI SDK with a different base_url.

`MockClient` returns stand-in answers with simulated latency so the whole app,
the tests and the eval script run without a key or any spend.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import random
import re
from dataclasses import dataclass
from typing import AsyncIterator, Protocol


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0


@dataclass
class Delta:
    text: str


class ModelClient(Protocol):
    async def list_models(self) -> list[str]: ...

    def stream_chat(self, model: str, messages: list[dict], max_tokens: int) -> AsyncIterator[Delta | Usage]: ...

    async def complete(self, model: str, messages: list[dict], max_tokens: int) -> tuple[str, Usage]: ...


class DOInferenceClient:
    def __init__(self, api_key: str, base_url: str, timeout_s: float):
        from openai import AsyncOpenAI

        self._client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=timeout_s, max_retries=1)

    async def list_models(self) -> list[str]:
        page = await self._client.models.list()
        return sorted(m.id for m in page.data)

    async def stream_chat(self, model, messages, max_tokens):
        """Call one model with streaming and yield its answer piece by piece.

        Input:  model="qwen3.8-max",
                messages=[{"role": "system", "content": "You are a helpful assistant..."},
                          {"role": "user", "content": "Explain precision vs recall."}],
                max_tokens=800
        Yields: Delta("Precision"), Delta(" is the share"), ... (one per chunk the server sends),
                then exactly one Usage(prompt_tokens=21, completion_tokens=180) at the end.
        Raises: openai.NotFoundError for an unknown model id, openai.APIError on server errors.
        """
        stream = await self._client.chat.completions.create(
            model=model,
            messages=messages,
            max_tokens=max_tokens,
            stream=True,
            stream_options={"include_usage": True},
        )
        usage = Usage()
        async for chunk in stream:
            if chunk.choices and chunk.choices[0].delta and chunk.choices[0].delta.content:
                yield Delta(chunk.choices[0].delta.content)
            if getattr(chunk, "usage", None):
                usage = Usage(chunk.usage.prompt_tokens or 0, chunk.usage.completion_tokens or 0)
        yield usage

    async def complete(self, model, messages, max_tokens):
        """Call one model without streaming; used for the judge and merge calls.

        Input:  model="anthropic-claude-sonnet-5.5", messages=[{"role": "user", "content": "<judge prompt>"}],
                max_tokens=600
        Output: ('{"scores": {"A": {"score": 4, "reason": "..."}}}', Usage(prompt_tokens=1240, completion_tokens=90))
        """
        r = await self._client.chat.completions.create(model=model, messages=messages, max_tokens=max_tokens)
        u = r.usage
        return r.choices[0].message.content or "", Usage(u.prompt_tokens if u else 0, u.completion_tokens if u else 0)


# ---------------------------------------------------------------- mock

_STYLES = {
    0: "Short answer: {gist}.",
    1: "Here is a step-by-step take.\n\n1. Restate the question: {q}\n2. Key idea: {gist}.\n3. Caveat: it depends on context and constraints.",
    2: "{gist}. In more detail, the main trade-off is speed versus accuracy, and the right choice depends on your workload.",
    3: "I think {gist}, although I'm not fully certain. You may want to verify with a second source.",
}


def _seed(*parts: str) -> int:
    return int(hashlib.sha256("|".join(parts).encode()).hexdigest()[:8], 16)


def _rough_tokens(text: str) -> int:
    return max(1, len(text) // 4)


class MockClient:
    """Deterministic stand-in. Answers differ by model in style, length and latency."""

    def __init__(self, models: list[str], fail_models: set[str] | None = None, speed: float = 1.0):
        self._models = models
        self._fail = fail_models or set()
        self._speed = speed

    async def list_models(self) -> list[str]:
        return sorted(set(self._models))

    def _answer(self, model: str, prompt: str) -> str:
        rnd = random.Random(_seed(model, prompt))
        q = prompt.strip().splitlines()[0][:120] if prompt.strip() else "(empty)"
        gist = f"[{model} stand-in] the answer to '{q[:60]}' hinges on {rnd.choice(['the data', 'the constraints', 'the definition', 'the scale'])}"
        return _STYLES[_seed(model) % 4].format(gist=gist, q=q)

    async def stream_chat(self, model, messages, max_tokens):
        """Stand-in for DOInferenceClient.stream_chat: same inputs, same outputs, no network.

        Input:  model="deepseek-v4.1-flash", messages=[..., {"role": "user", "content": "Explain precision vs recall."}]
        Yields: Delta("Short "), Delta("answer: "), ... after a fake time-to-first-token delay,
                then Usage(prompt_tokens=13, completion_tokens=35).
        Raises: RuntimeError("model not found: nope") for an id it doesn't know, like the real API.
        """
        if model in self._fail:
            await asyncio.sleep(0.05)
            raise RuntimeError(f"mock failure for {model}")
        if model not in self._models:  # like the real API, an unknown id fails
            await asyncio.sleep(0.05)
            raise RuntimeError(f"model not found: {model}")
        prompt = messages[-1]["content"]
        text = self._answer(model, prompt)
        rnd = random.Random(_seed("lat", model))
        first_token_delay = rnd.uniform(0.15, 0.9) * self._speed
        per_token = rnd.uniform(0.005, 0.03) * self._speed
        await asyncio.sleep(first_token_delay)
        for word in re.findall(r"\S+\s*", text):
            await asyncio.sleep(per_token)
            yield Delta(word)
        yield Usage(_rough_tokens(prompt), _rough_tokens(text))

    async def complete(self, model, messages, max_tokens):
        """Stand-in for DOInferenceClient.complete: returns fake judge JSON or a fixed merge text."""
        prompt = messages[-1]["content"]
        await asyncio.sleep(0.2 * self._speed)
        if "### Answer" in prompt and "JSON" in prompt:  # judge call
            labels = re.findall(r"### Answer ([A-Z])", prompt)
            scores = {}
            for lab in labels:
                body = prompt.split(f"### Answer {lab}", 1)[1].split("### Answer", 1)[0]
                s = 2 + (_seed(body) % 4)  # 2..5
                if "not fully certain" in body:
                    s = max(1, s - 1)
                scores[lab] = {"score": s, "reason": f"stand-in judge: {'clear' if s >= 4 else 'thin'} answer"}
            text = json.dumps({"scores": scores})
        else:  # merge call
            text = (
                "Combined answer (stand-in): most models agree on the core point; "
                "they differ on how much detail and caveats to give.\n\n"
                "- Agreement: the answer depends on context.\n"
                "- Disagreement: one model hedges more than the others."
            )
        return text, Usage(_rough_tokens(prompt), _rough_tokens(text))
