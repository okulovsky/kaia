import re


def tokenize(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r"\w+", text.casefold()))


def contains_target(tokens: tuple[str, ...], targets) -> bool:
    return any(
        tokens[start : start + len(target)] == target
        for target in targets
        for start in range(len(tokens) - len(target) + 1)
    )
