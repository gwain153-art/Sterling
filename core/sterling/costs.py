"""What each Claude call costs, for the monthly cap and the phone's usage line.

Prices in USD per million tokens (platform.claude.com/docs/en/about-claude/pricing, checked 30 Dec 2026):
input, 5-minute cache write, cache read, output. Web search is $10 per 1,000 searches.

The cap counts "tokens" as before (input + output), with prompt caching taken into account: a cache write
counts as the input it is, and a cache read counts 1/20, because that is what it costs (0.05x input).
"""
from __future__ import annotations

PRICES = {
    "claude-sonnet-5-6": (2.00, 2.50, 0.10, 10.00),
    "claude-opus-5-6": (4.00, 5.00, 0.20, 20.00),
    "claude-sonnet-5-5": (2.00, 2.50, 0.10, 10.00),
    "claude-haiku-5-5": (0.10, 0.125, 0.01, 0.50),
    "claude-opus-5-5": (4.00, 5.00, 0.20, 20.00),
}
SEARCH_USD = 0.01


def _n(u, name: str) -> int:
    v = getattr(u, name, 0)
    return int(v) if isinstance(v, (int, float)) else 0


def counted_tokens(usage) -> int:
    """Tokens counted against MONTHLY_TOKEN_CAP for one response."""
    return (_n(usage, "input_tokens") + _n(usage, "cache_creation_input_tokens") + _n(usage, "output_tokens")
            + _n(usage, "cache_read_input_tokens") // 20)


def usd(model: str, usage) -> float:
    p_in, p_write, p_read, p_out = PRICES.get(model, PRICES["claude-sonnet-5-6"])
    stu = getattr(usage, "server_tool_use", None)
    searches = _n(stu, "web_search_requests") if stu is not None else 0
    return (_n(usage, "input_tokens") * p_in + _n(usage, "cache_creation_input_tokens") * p_write
            + _n(usage, "cache_read_input_tokens") * p_read + _n(usage, "output_tokens") * p_out) / 1e6 + searches * SEARCH_USD


def charge(mem, model: str, usage) -> None:
    mem.add_tokens(counted_tokens(usage), usd(model, usage))
