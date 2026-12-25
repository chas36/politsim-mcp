"""The only decoder for the forum's answers, including the one that decides who somebody is."""

import json
import math
from typing import Any


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """An object that names a member twice could mean two things, so it means nothing."""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("repeated member")
    return result


def _constant(_name: str) -> Any:
    raise ValueError("not a JSON number")  # NaN, Infinity, -Infinity


def _float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):  # 1e999
        raise ValueError("number out of range")
    return value


def loads(raw: bytes | bytearray) -> Any:
    """Decode UTF-8 JSON or raise ValueError. The error never quotes the input."""
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_constant, parse_float=_float)
    except (ValueError, RecursionError):
        raise ValueError("invalid JSON") from None
