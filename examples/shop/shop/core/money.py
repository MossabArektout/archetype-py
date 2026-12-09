def total(items: list[dict]) -> int:
    return sum(item["price"] for item in items)
