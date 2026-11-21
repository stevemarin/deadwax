"""What each Claude call cost, so prices for scan plans come from measurements
(docs/ROADMAP.md, Phase 0) instead of guesses.

Prices are Anthropic first-party list prices in USD per million tokens, as of
2026-11. They change: update the table when they do. A model that isn't listed
gets cost None (the tokens are still logged, so costs can be recomputed later).
"""

from __future__ import annotations

import math

# model prefix -> (input, output) USD per million tokens
PRICES: dict[str, tuple[float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}
# Haiku 5.5 charges more once a prompt passes 100K tokens.
LONG_PROMPT: dict[str, tuple[int, tuple[float, float]]] = {
    "claude-haiku-5-5": (100_000, (0.50, 2.50)),
}
CACHE_WRITE = 1.25  # x input price
CACHE_READ = 0.10  # x input price


def usage_dict(usage) -> dict:
    """The token counts we keep from an SDK `usage` object (missing fields -> 0)."""
    return {
        "input_tokens": getattr(usage, "input_tokens", 0) or 0,
        "output_tokens": getattr(usage, "output_tokens", 0) or 0,
        "cache_write_tokens": getattr(usage, "cache_creation_input_tokens", 0) or 0,
        "cache_read_tokens": getattr(usage, "cache_read_input_tokens", 0) or 0,
    }


def _prices(model: str, prompt_tokens: int) -> tuple[float, float] | None:
    for prefix, price in PRICES.items():
        if model.startswith(prefix):
            limit, long_price = LONG_PROMPT.get(prefix, (0, price))
            return long_price if limit and prompt_tokens > limit else price
    return None


def cost_usd(model: str, usage: dict) -> float | None:
    prompt = usage["input_tokens"] + usage["cache_write_tokens"] + usage["cache_read_tokens"]
    price = _prices(model, prompt)
    if price is None:
        return None
    inp, out = price
    return (
        usage["input_tokens"] * inp
        + usage["cache_write_tokens"] * inp * CACHE_WRITE
        + usage["cache_read_tokens"] * inp * CACHE_READ
        + usage["output_tokens"] * out
    ) / 1_000_000


def percentile(values: list[float], p: float) -> float | None:
    """Nearest-rank percentile (p in 0..100); None for no values."""
    if not values:
        return None
    s = sorted(values)
    return s[max(0, math.ceil(p / 100 * len(s)) - 1)]


def report(calls: list[dict]) -> dict:
    """Cost per record (all Claude calls made for one item: extraction, comparison,
    re-runs after answers), overall and per capture mode. `calls` are api_calls rows."""
    per_item: dict[str, dict] = {}
    unpriced = 0
    for c in calls:
        if c["cost_usd"] is None:
            unpriced += 1
        if c["stage"] == "detect":  # one per group photo, not per record: see by_stage
            continue
        it = per_item.setdefault(c["item_id"], {"cost": 0.0, "calls": 0, "mode": None})
        it["calls"] += 1
        it["mode"] = c["capture_mode"] or it["mode"]  # latest known mode wins
        if c["cost_usd"] is not None:
            it["cost"] += c["cost_usd"]

    def stats(items: list[dict]) -> dict:
        costs = [i["cost"] for i in items]
        return {
            "records": len(items),
            "calls": sum(i["calls"] for i in items),
            "total_usd": sum(costs),
            "mean_usd": sum(costs) / len(costs) if costs else None,
            "median_usd": percentile(costs, 50),
            "p95_usd": percentile(costs, 95),
            "max_usd": max(costs) if costs else None,
        }

    items = list(per_item.values())
    stages: dict[str, list[float]] = {}
    for c in calls:
        if c["cost_usd"] is not None:
            stages.setdefault(c["stage"], []).append(c["cost_usd"])
    return {
        "overall": stats(items),
        "by_mode": {
            m: stats([i for i in items if (i["mode"] or "unknown") == m])
            for m in sorted({i["mode"] or "unknown" for i in items})
        },
        "by_stage": {
            s: {"calls": len(v), "median_usd": percentile(v, 50), "p95_usd": percentile(v, 95)}
            for s, v in sorted(stages.items())
        },
        "models": sorted({c["model"] for c in calls}),
        "unpriced_calls": unpriced,
    }
