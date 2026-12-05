"""Settings and the model catalog.

Model IDs and prices come from DigitalOcean's docs as read on 2026-11-30.
DO deprecates models often (a deprecation list was dated 2026-11-23), so
check `GET /v1/models` before a demo and edit the defaults here or in .env.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _load_dotenv(path: str = ".env") -> None:
    """Tiny .env loader so we don't need python-dotenv."""
    if not os.path.exists(path):
        return
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


_load_dotenv()


@dataclass(frozen=True)
class Price:
    """USD per 1M tokens."""
    input: float
    output: float


# From docs.digitalocean.com/products/inference/details/pricing (re-checked 2026-12-03).
# None = not looked up yet; the UI then shows tokens without a dollar figure.
PRICES: dict[str, Price | None] = {
    "openai-gpt-oss-120b": Price(0.10, 0.70),
    "deepseek-v4.1-flash": Price(0.30, 1.20),
    "anthropic-claude-sonnet-5.5": Price(2.00, 10.00),
    "anthropic-claude-haiku-5.5": Price(0.10, 0.50),
    "qwen3.8-max": Price(2.00, 6.00),
}
# Note: llama-4-maverick was dropped from serverless (dedicated-only, per DO docs read 2026-12-03).


def _csv(name: str, default: list[str]) -> list[str]:
    raw = os.environ.get(name, "").strip()
    return [x.strip() for x in raw.split(",") if x.strip()] if raw else default


@dataclass
class Settings:
    api_key: str = field(default_factory=lambda: os.environ.get("DO_MODEL_ACCESS_KEY", ""))
    base_url: str = field(
        default_factory=lambda: os.environ.get("DO_INFERENCE_BASE_URL", "https://inference.do-ai.run/v1")
    )
    # Diverse on purpose: different families, sizes and prices.
    candidates: list[str] = field(
        default_factory=lambda: _csv(
            "CANDIDATE_MODELS",
            ["openai-gpt-oss-120b", "deepseek-v4.1-flash", "qwen3.8-max"],
        )
    )
    # Judge and merger are NOT in the candidate list, to avoid self-preference bias.
    judge_model: str = field(default_factory=lambda: os.environ.get("JUDGE_MODEL", "anthropic-claude-sonnet-5.5"))
    merge_model: str = field(default_factory=lambda: os.environ.get("MERGE_MODEL", "anthropic-claude-sonnet-5.5"))
    max_tokens: int = int(os.environ.get("MAX_TOKENS", "800"))
    timeout_s: float = float(os.environ.get("MODEL_TIMEOUT_S", "45"))
    db_path: str = os.environ.get("DB_PATH", "data/compare.sqlite")

    @property
    def mock(self) -> bool:
        return not self.api_key


def cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float | None:
    """Price one call from the PRICES table (USD per 1M tokens).

    Example: cost_usd("qwen3.8-max", 21, 180) -> (21*2.00 + 180*6.00) / 1e6 = 0.001122
    Returns None for a model missing from PRICES, which the page shows as "price n/a".
    """
    p = PRICES.get(model)
    if p is None:
        return None
    return (prompt_tokens * p.input + completion_tokens * p.output) / 1_000_000


settings = Settings()
