"""Model prices and cost arithmetic (Decimal USD per million tokens; never floats).

Prices are Anthropic first-party list prices (2026-11). Unknown models are priced at the ceiling of the
table so the budget fails safe. Update this table when prices or models change (code review required).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_UP, Decimal

from app.domains.agents.canonical import canonical_json

MILLION = Decimal(1_000_000)
USD_QUANTUM = Decimal("0.00000001")  # NUMERIC(20, 8)
# Upper bound for a byte-level tokenizer: every token covers at least one byte of UTF-8, so N bytes are at
# most N tokens, whatever the script (real text averages ~4 bytes per token; rare characters can take one
# token per byte). The reservation must never be below the bill.
BYTES_PER_TOKEN_ESTIMATE = 1
REQUEST_OVERHEAD_TOKENS = 1_000
# The largest picture a model looks at in full (2,576 pixels a side) is 4,784 tokens; larger ones are scaled
# down.
IMAGE_TOKENS = 5_000
SCRIPTED_MODEL_ID = "scripted-planner-v1"
SCRIPTED_DIRECTOR_MODEL_ID = "scripted-director-v1"


@dataclass(frozen=True)
class ModelPrice:
    input: Decimal
    output: Decimal
    cache_write: Decimal  # 5-minute cache writes
    cache_read: Decimal


PRICES: dict[str, ModelPrice] = {
    "claude-opus-5-5": ModelPrice(Decimal("4"), Decimal("20"), Decimal("5"), Decimal("0.20")),
    "claude-opus-5": ModelPrice(Decimal("5"), Decimal("25"), Decimal("6.25"), Decimal("0.50")),
    "claude-opus-4-8": ModelPrice(Decimal("5"), Decimal("25"), Decimal("6.25"), Decimal("0.50")),
    "claude-sonnet-5-5": ModelPrice(Decimal("2"), Decimal("10"), Decimal("2.50"), Decimal("0.10")),
    SCRIPTED_MODEL_ID: ModelPrice(Decimal(0), Decimal(0), Decimal(0), Decimal(0)),
    SCRIPTED_DIRECTOR_MODEL_ID: ModelPrice(Decimal(0), Decimal(0), Decimal(0), Decimal(0)),
}
CEILING = ModelPrice(
    input=max(p.input for p in PRICES.values()),
    output=max(p.output for p in PRICES.values()),
    cache_write=max(p.cache_write for p in PRICES.values()),
    cache_read=max(p.cache_read for p in PRICES.values()),
)


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def __add__(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
        )


def quantize(amount: Decimal) -> Decimal:
    return amount.quantize(USD_QUANTUM, rounding=ROUND_UP)


def price_for(model_id: str | None) -> ModelPrice:
    return PRICES.get(model_id or "", CEILING)


def cost_of(usage: TokenUsage, price: ModelPrice) -> Decimal:
    total = (
        Decimal(usage.input_tokens) * price.input
        + Decimal(usage.output_tokens) * price.output
        + Decimal(usage.cache_write_tokens) * price.cache_write
        + Decimal(usage.cache_read_tokens) * price.cache_read
    )
    return quantize(total / MILLION)


def estimate_input_tokens(system_prompt: str, user_message: str, tools: object) -> int:
    size = len(system_prompt.encode()) + len(user_message.encode()) + len(canonical_json(tools).encode())
    return size // BYTES_PER_TOKEN_ESTIMATE + REQUEST_OVERHEAD_TOKENS


def worst_case_cost(input_tokens: int, max_output_tokens: int, *, attempts: int) -> Decimal:
    """Upper bound for one model call: every input token billed as a cache write at the highest price
    and ``max_output_tokens`` of output, for each attempt (a refusal fallback can add a second attempt)."""
    one = Decimal(input_tokens) * CEILING.cache_write + Decimal(max_output_tokens) * CEILING.output
    return quantize(one * attempts / MILLION)


def worst_case_cost_for(
    model_id: str, *, input_bytes: int, max_output_tokens: int, images: int = 0
) -> Decimal:
    """The same for one attempt with one known model and no fallback, at that model's own price. Every input
    token is billed at the dearest of the ways a model bills input."""
    price = price_for(model_id)
    tokens = input_bytes // BYTES_PER_TOKEN_ESTIMATE + REQUEST_OVERHEAD_TOKENS + images * IMAGE_TOKENS
    dearest = max(price.input, price.cache_write, price.cache_read)
    return quantize((Decimal(tokens) * dearest + Decimal(max_output_tokens) * price.output) / MILLION)
