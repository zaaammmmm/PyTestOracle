"""Synthetic production module used for diff-paired corpus evaluation."""


def discount(price: float) -> float:
    if price < 0:
        raise ValueError("negative price")
    return price * 0.9


def parse_amount(raw: str) -> int:
    if not raw:
        raise ValueError("empty")
    return int(raw)


class Cart:
    def __init__(self) -> None:
        self.saved = False

    def save(self) -> None:
        self.saved = True
