"""Removes repeated passages before they are sent, and billed, to the model.

TK prints the same FAQ answer on several pages, often shortened on an overview
page. A passage is only dropped if its full wording appears in another passage, so
every condition, exception and amount is still sent. Similar passages stay:
the pages for care levels 3 and 4 differ only in their amounts.
"""

from collections.abc import Sequence

from insurance_bot.index.hybrid import body_text


def drop_repeated(rows: Sequence[dict]) -> list[dict]:
    """Drops passages whose full text is part of another passage.

    Args:
        rows: Passages, best first.

    Returns:
        The other passages, in order. One that replaces a dropped passage from
        another place gets ``also_under``: the heading paths it also appears
        under, because a heading can say whom a rule applies to.
    """
    bodies = [f" {body_text(row['text'])} " for row in rows]
    keeper = list(range(len(rows)))  # the position of the passage that stands in for each
    for i, body in enumerate(bodies):
        for j, other in enumerate(bodies):
            if i != j and body.strip() and body in other and (body != other or j < i):
                keeper[i] = j
                break

    def final(i: int) -> int:
        return i if keeper[i] == i else final(keeper[i])

    also_under: dict[int, list[list[str]]] = {}
    for i, row in enumerate(rows):
        j, path = final(i), list(row["heading_path"])
        paths = also_under.setdefault(j, [])
        if i != j and path != list(rows[j]["heading_path"]) and path not in paths:
            paths.append(path)
    return [{**row, "also_under": also_under[i]} if also_under.get(i) else row
            for i, row in enumerate(rows) if final(i) == i]


def limit_evidence(rows: Sequence[dict], max_chars: int) -> list[dict]:
    """Bounds how much text is sent to the model.

    Passages are kept whole, because half a passage can lose the condition at its end.

    Args:
        rows: Passages, best first.
        max_chars: Most characters of passage text in total.

    Returns:
        The passages that fit, best first. The first one is always kept.
    """
    kept, used = [], 0
    for row in rows:
        if not kept or used + len(row["text"]) <= max_chars:
            kept.append(row)
            used += len(row["text"])
    return kept
