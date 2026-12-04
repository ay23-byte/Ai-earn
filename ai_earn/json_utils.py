"""Centralized exact JSON serialization and integer coercion utilities.

Standard-library only. Safely serializes PostgreSQL NUMERIC/Decimal values,
dates/datetimes, UUIDs, and binary/row types while preserving exact integer paise
semantics across SQLite and PostgreSQL backends.
"""

from __future__ import annotations

from collections.abc import Mapping
import datetime
from decimal import Decimal
import json
import math
from typing import Any
import uuid


def exact_int(value: Any, default: int = 0) -> int:
    """Coerce SQLite int or PostgreSQL Decimal/NUMERIC integral aggregate to Python int."""
    if value is None:
        return default
    if isinstance(value, bool):
        raise TypeError("Boolean value cannot be coerced to exact integer.")
    if isinstance(value, int):
        return value
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Non-finite Decimal cannot be coerced to exact integer.")
        integral = value.to_integral_value()
        if value != integral:
            raise ValueError(f"Non-integral Decimal {value!r} cannot be coerced to exact integer.")
        return int(integral)
    return int(value)


def _decimal_to_json(value: Decimal) -> int | float | str:
    if not value.is_finite():
        return str(value)
    integral = value.to_integral_value()
    if value == integral:
        return int(integral)
    converted = float(value)
    return converted if math.isfinite(converted) else str(value)


def to_json_safe(value: Any) -> Any:
    """Recursively convert Python/DB values into strict JSON-serializable primitives."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, Decimal):
        return _decimal_to_json(value)
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    if isinstance(value, Mapping):
        return {str(k): to_json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [to_json_safe(item) for item in value]
    if hasattr(value, "keys") and callable(value.keys):
        return {str(k): to_json_safe(value[k]) for k in value.keys()}
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def safe_json_default(value: Any) -> Any:
    """json.dumps(default=...) adapter for exact Decimal, date, UUID, and row types."""
    if isinstance(value, Decimal):
        return _decimal_to_json(value)
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    if isinstance(value, (set, frozenset)):
        return [to_json_safe(item) for item in value]
    if hasattr(value, "keys") and callable(value.keys):
        return {str(k): to_json_safe(value[k]) for k in value.keys()}
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def safe_json_dumps(value: Any, **kwargs: Any) -> str:
    """Serialize payload with centralized exact Decimal/date/UUID handling."""
    return json.dumps(to_json_safe(value), default=safe_json_default, **kwargs)
