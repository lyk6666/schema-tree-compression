from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any

from .common import compact_size, natural_key


@dataclass(frozen=True)
class KeyPattern:
    name: str
    label: str
    regex: str
    requires_map_hint: bool = False

    def matches(self, key: str) -> bool:
        return re.fullmatch(self.regex, key) is not None


KEY_PATTERNS = (
    KeyPattern(
        "date",
        "YYYY-MM-DD",
        r"^\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])$",
    ),
    KeyPattern("year_month", "YYYY-MM", r"^\d{4}-(?:0[1-9]|1[0-2])$"),
    KeyPattern("year", "YYYY", r"^(?:19|20)\d{2}$"),
    KeyPattern(
        "uuid",
        "UUID",
        r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$",
    ),
    KeyPattern(
        "prefixed_id",
        "PREFIX:ID",
        r"^[A-Za-z][A-Za-z0-9_-]*:[A-Za-z0-9_.-]+$",
    ),
    KeyPattern(
        "compound_id",
        "COMPOUND_ID",
        r"^[A-Za-z][A-Za-z0-9]*[_-]\d+(?:[_-]\d+)*$",
    ),
    KeyPattern("delimited_key", "DELIMITED_KEY", r"^.+::.+$"),
    KeyPattern(
        "grade_span",
        "GRADE_SPAN",
        r"^(?:K|P|Adult|Ungraded|unknown_grade_span|\d{1,2})"
        r"(?:-(?:K|\d{1,2}))?$",
    ),
    KeyPattern("integer", "INTEGER", r"^\d+$"),
    KeyPattern("category", "CATEGORY", r"^.+$", requires_map_hint=True),
)


def path_has_map_hint(path: str) -> bool:
    field_name = path.rsplit(".", 1)[-1].replace("[]", "")
    return bool(
        re.search(
            r"(?:^by_|_by_|_per_|lookup|mapping|index|inventory|metrics|history)",
            field_name.lower(),
        )
    )


def classify_key(key: str, path: str) -> KeyPattern | None:
    for pattern in KEY_PATTERNS:
        if pattern.name == "grade_span" and "grade_span" not in path.lower():
            continue
        if pattern.requires_map_hint and not path_has_map_hint(path):
            continue
        if pattern.matches(key):
            return pattern
    return None


def encode_exact_keys(keys: list[str]) -> dict[str, Any]:
    ordered = sorted(set(keys), key=natural_key)
    if ordered and all(value.isdigit() for value in ordered):
        widths = {len(value) for value in ordered}
        numbers = [int(value) for value in ordered]
        if len(set(numbers)) == len(numbers) and numbers == list(
            range(numbers[0], numbers[-1] + 1)
        ):
            encoded: dict[str, Any] = {
                "kind": "integer_range",
                "start": numbers[0],
                "end": numbers[-1],
            }
            if len(widths) == 1:
                encoded["width"] = next(iter(widths))
            if compact_size(encoded) < compact_size({"kind": "list", "values": ordered}):
                return encoded

    prefix = os.path.commonprefix(ordered) if ordered else ""
    if len(prefix) >= 3 and all(len(value) > len(prefix) for value in ordered):
        encoded = {
            "kind": "prefix",
            "prefix": prefix,
            "suffixes": [value[len(prefix) :] for value in ordered],
        }
        if compact_size(encoded) < compact_size({"kind": "list", "values": ordered}):
            return encoded

    return {"kind": "list", "values": ordered}


def decode_exact_keys(encoding: dict[str, Any]) -> list[str]:
    kind = encoding.get("kind")
    if kind == "integer_range":
        start = int(encoding["start"])
        end = int(encoding["end"])
        width = encoding.get("width")
        values = range(start, end + 1)
        if isinstance(width, int):
            return [str(value).zfill(width) for value in values]
        return [str(value) for value in values]
    if kind == "prefix":
        prefix = str(encoding.get("prefix", ""))
        return [prefix + str(value) for value in encoding.get("suffixes", [])]
    return [str(value) for value in encoding.get("values", [])]

