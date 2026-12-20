"""Token and cost bookkeeping. Prices are PLACEHOLDERS (USD per million tokens): replace with your contracted rates."""

PRICE_IN, PRICE_OUT = 3.0, 15.0


class Ledger:
    def __init__(self) -> None:
        self.input_tokens = 0
        self.output_tokens = 0
        self.calls = 0

    def add(self, usage) -> None:
        self.input_tokens += usage.input_tokens
        self.output_tokens += usage.output_tokens
        self.calls += 1

    @property
    def usd(self) -> float:
        return (self.input_tokens * PRICE_IN + self.output_tokens * PRICE_OUT) / 1e6

    def summary(self) -> dict:
        return {"calls": self.calls, "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "est_usd": round(self.usd, 5), "note": "placeholder pricing"}
