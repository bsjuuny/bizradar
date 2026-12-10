"""The checked-in API samples are public: personal and business identifiers stay fake."""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
FILES = sorted(FIXTURES.glob("*/*.json"))

# field name pattern -> the only shapes allowed (empty values are always fine)
RULES = [
    (r"(OfclNm|^exctvNm|CeoNm)$", r"(담당자|집행관|대표자)\d*"),
    (r"(TelNo|FaxNo|^prch_cnpl_no)$", r"[0-9-]*0000[0-9-]*"),
    (r"Bizno$", r"[0-9-]*00000[0-9-]*"),
    (r"EmailAdrs$", r"[\w.+-]+@example\.(com|test)"),
    (r"^bidwinnrNm$", r"예시업체\d*"),
]
PHONE = re.compile(r"(?<![\w.=/_-])0\d{1,2}[-) .]\s?\d{3,4}[-. ](?!0000)\d{4}(?!\d)")


def _fields(node: Any, name: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _fields(value, key)
    elif isinstance(node, list):
        for value in node:
            yield from _fields(value, name)
    elif node not in (None, ""):
        yield name, str(node)


@pytest.mark.parametrize("path", FILES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_fixture_identifiers_are_pseudonymized(path):
    offending = set()
    for name, value in _fields(json.loads(path.read_text(encoding="utf-8"))):
        for field, allowed in RULES:
            if re.search(field, name) and not re.fullmatch(allowed, value):
                offending.add(name)
        if PHONE.search(value):
            offending.add(f"{name} (phone number)")
    # Field names only: a failure message must not repeat the values.
    assert not offending, sorted(offending)
