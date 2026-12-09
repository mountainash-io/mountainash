"""Faithful Arrow construction from Python values.

Python values are scanned once per column. The scan collects what Arrow needs to
build the column exactly (value families, decimal precision and scale, text size,
time zones) and detects the mixes PyArrow accepts silently. Construction only
represents values: it never rounds, stringifies, parses or guesses. Anything a
column cannot hold exactly is a ``PydataConstructionError``; lenient conversion
belongs to ``Relation.conform``.

Columns that hold values Arrow cannot represent (UUID, ``Path``, ``Enum``,
arbitrary objects, time-zone-aware ``time``) are kept as the original Python
objects in a Polars ``Object`` column; the result is then a Polars frame.
"""
from __future__ import annotations

import datetime as _dt
import enum
import struct
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Mapping, Sequence

import pyarrow as pa

from mountainash.core.errors import PydataConstructionError

if TYPE_CHECKING:
    import polars as pl

_OFFSET_LIMIT = 2**31 - 1  # Arrow string/binary offsets are int32
_INT64_MIN, _INT64_MAX = -(2**63), 2**63 - 1
_FLOAT_EXACT_INT = {16: 2**11, 32: 2**24, 64: 2**53}
_UNIT_MICROSECONDS = {"s": 1_000_000, "ms": 1_000, "us": 1, "ns": 1}  # microseconds per declared unit step
_EPOCH = _dt.datetime(1970, 1, 1)
_NS_LIMIT_US = (2**63 - 1) // 1000  # microseconds an int64 of nanoseconds spans
_ARROW_ERRORS = (pa.ArrowInvalid, pa.ArrowTypeError, pa.ArrowNotImplementedError, OverflowError)

_EXACT_FAMILY: dict[type, str] = {
    bool: "bool", int: "int", float: "float", str: "str", bytes: "bytes",
    Decimal: "decimal", _dt.date: "date", _dt.timedelta: "duration",
    list: "list", tuple: "list", dict: "struct",
}
_NUMPY_KIND = {"b": "bool", "i": "int", "u": "int", "f": "float", "U": "str", "S": "bytes",
               "M": "np_time", "m": "np_time"}
_SUBCLASS_FAMILY = (
    (bool, "bool"), (int, "int"), (float, "float"), (str, "str"), (bytes, "bytes"),
    (bytearray, "bytes"), (Decimal, "decimal"), (_dt.date, "date"),
    (_dt.timedelta, "duration"), (list, "list"), (tuple, "list"), (dict, "struct"),
)


class _NotArrow(Exception):
    """A value Arrow cannot represent was found in an undeclared column (``enum``: a member was seen)."""

    def __init__(self, enum: bool, kind: type, row: int) -> None:
        super().__init__()
        self.enum, self.kind, self.row = enum, kind, row


class ObjectColumn:
    """The original Python objects of one column, bound for a Polars Object column."""

    __slots__ = ("values", "enum")

    def __init__(self, values: list[Any], enum: bool = False) -> None:
        self.values = values
        self.enum = enum


def _family(value: Any) -> str:
    """Value family for anything that is not an exact builtin scalar/container."""
    if isinstance(value, _dt.datetime):
        return "datetime_aware" if value.utcoffset() is not None else "datetime"
    if type(value).__module__ == "numpy" and hasattr(value, "dtype"):
        return _NUMPY_KIND.get(value.dtype.kind, "object")
    if isinstance(value, enum.Enum):
        return "object"  # members keep their identity; flattening to the value would lose it
    if isinstance(value, _dt.time):
        return "object" if value.tzinfo is not None else "time"  # Arrow time has no offset
    for base, family in _SUBCLASS_FAMILY:
        if isinstance(value, base):
            return family
    return "object"


def _error(column: str, value: Any, row: int | None, why: str) -> PydataConstructionError:
    kind = type(value) if value is not None else None
    where = f" (first {kind.__qualname__} at row {row})" if kind is not None and row is not None else ""
    return PydataConstructionError(f"column {column!r}: {why}{where}", column=column, python_type=kind, row=row)


class _Checks:
    """What a declared type needs verified while its values are scanned (no later pass)."""

    __slots__ = ("allowed", "int_target", "int_range", "float_bits", "unit", "unit_name", "decimal", "fixed_bytes")

    def __init__(self, declared: pa.DataType | None) -> None:
        kinds = pa.types
        self.allowed = None if declared is None else _allowed_families(declared)
        self.int_target = declared is not None and kinds.is_integer(declared)
        self.int_range = None
        if self.int_target:
            bits = declared.bit_width
            self.int_range = (0, 2**bits - 1) if kinds.is_unsigned_integer(declared) else (-(2 ** (bits - 1)), 2 ** (bits - 1) - 1)
        self.float_bits = declared.bit_width if declared is not None and kinds.is_floating(declared) else None
        self.unit = self.unit_name = None
        if declared is not None and (kinds.is_timestamp(declared) or kinds.is_time(declared) or kinds.is_duration(declared)):
            self.unit, self.unit_name = _UNIT_MICROSECONDS[declared.unit], declared.unit
        self.fixed_bytes = declared.byte_width if declared is not None and kinds.is_fixed_size_binary(declared) else None
        self.decimal = declared if declared is not None and kinds.is_decimal(declared) else None

    def any(self) -> bool:
        return (self.int_target or self.float_bits is not None or self.unit is not None
                or self.decimal is not None or self.fixed_bytes is not None)


class _Scan:
    """Everything one pass over a column learns (and, for declared types, verifies and rewrites)."""

    __slots__ = ("first", "kind", "native", "numpy", "hi", "lo", "big_row", "wide_row",
                 "size", "whole", "scale", "zones", "enum", "values")

    def __init__(self, values: Sequence[Any]) -> None:
        self.first: dict[str, int] = {}        # family -> first row (top-level position)
        self.kind: dict[str, type] = {}        # family -> Python type first seen
        self.native: set[str] = set()          # families seen as plain Python values
        self.numpy: dict[str, dict[Any, int]] = {}  # family -> numpy dtypes seen
        self.hi = self.lo = 0                  # extreme ints
        self.big_row: int | None = None        # first int outside int64
        self.wide_row: int | None = None       # first int beyond 2^53
        self.size = 0                          # UTF-8 bytes of text / bytes length
        self.whole, self.scale = 0, 0          # Decimal digits left / right of the point
        self.zones: dict[Any, tuple[int, Any]] = {}  # zone identity -> (first row, value)
        self.enum = False                      # an Enum member was seen
        self.values = values                   # rewritten copy when exact integral floats were converted


def _scan(name: str, values: Sequence[Any], rows: Sequence[int] | None, declared: pa.DataType | None = None) -> _Scan:
    s = _Scan(values)
    first, exact = s.first, _EXACT_FAMILY
    checks = _Checks(declared)
    verify = checks.any()
    out: list[Any] | None = None
    for i, value in enumerate(values):
        if value is None:
            continue
        row = i if rows is None else rows[i]
        family = exact.get(type(value))
        is_numpy = False
        if family is None:
            family = _family(value)
            is_numpy = type(value).__module__ == "numpy"
            if family == "object" and isinstance(value, enum.Enum):
                s.enum = True
        if family not in first:
            if checks.allowed is not None and family not in checks.allowed:
                raise PydataConstructionError(  # in row order, so the earliest offender of any kind wins
                    f"column {name!r}: declared {declared} cannot hold {type(value).__qualname__} values "
                    f"(first at row {row}); convert them with conform",
                    column=name, python_type=type(value), row=row,
                )
            first[family] = row
            s.kind[family] = type(value)
            if not is_numpy:
                s.native.add(family)
        elif not is_numpy and s.numpy and family in s.numpy:
            s.native.add(family)
        if is_numpy:
            s.numpy.setdefault(family, {}).setdefault(value.dtype, row)
        if family == "int":
            number = int(value)
            if number > s.hi:
                s.hi = number
            elif number < s.lo:
                s.lo = number
            if s.big_row is None and not _INT64_MIN <= number <= _INT64_MAX:
                s.big_row = row
            if s.wide_row is None and abs(number) > 2**53:
                s.wide_row = row
            if verify:
                _check_int(name, checks, value, number, row)
        elif family == "float":
            if is_numpy and value.dtype.itemsize > 8:  # extended precision: Arrow has no such float; a double must hold it
                narrowed = float(value)
                if narrowed == narrowed and narrowed != value:
                    raise _error(name, value, row, "the extended-precision float is not exact as a double")
                if out is None:
                    out = list(values)
                out[i] = value = narrowed
            if verify:
                if checks.int_target:
                    out = _integral_float(name, checks, values, out, i, value, row)
                elif checks.float_bits is not None:
                    if checks.float_bits < 64:
                        _check_narrow_float(name, checks.float_bits, value, row)
                    if is_numpy:  # Arrow's narrower float builders accept only Python floats here
                        if out is None:
                            out = list(values)
                        out[i] = float(value)
        elif family == "str":
            s.size += len(value) if value.isascii() else len(value.encode())
        elif family == "bytes":
            s.size += len(value)
            if checks.fixed_bytes is not None and len(value) != checks.fixed_bytes:
                raise _error(name, value, row, f"the value has {len(value)} bytes; the declared type holds {checks.fixed_bytes}")
        elif family == "decimal":
            _, digits, exponent = value.as_tuple()
            if not isinstance(exponent, int):
                raise _error(name, value, row, "Decimal NaN/Infinity cannot be represented")
            whole = len(digits) + exponent if exponent >= 0 else max(len(digits) + exponent, 0)
            scale = -exponent if exponent < 0 else 0
            s.whole, s.scale = max(s.whole, whole), max(s.scale, scale)
            if checks.decimal is not None and (scale > checks.decimal.scale
                                               or whole > checks.decimal.precision - checks.decimal.scale):
                raise _error(name, value, row, f"Decimal does not fit {checks.decimal} exactly")
        elif family == "datetime_aware":
            zone = getattr(value.tzinfo, "key", None) or getattr(value.tzinfo, "zone", None)
            s.zones.setdefault(zone if zone is not None else value.utcoffset(), (row, value))
        if checks.unit is not None and family in ("datetime", "datetime_aware", "time", "duration"):
            _check_unit(name, checks, family, value, row)
    if out is not None:
        s.values = out
    return s


def _check_int(name: str, checks: _Checks, value: Any, number: int, row: int) -> None:
    if checks.int_range is not None and not checks.int_range[0] <= number <= checks.int_range[1]:
        raise _error(name, value, row, "the int is outside the declared integer type")
    if checks.float_bits is not None:
        limit = _FLOAT_EXACT_INT[max(checks.float_bits, 16)]
        if abs(number) > limit:
            raise _error(name, value, row, f"the int is not exact in a {checks.float_bits}-bit float")
    if checks.decimal is not None and number and len(str(abs(number))) > checks.decimal.precision - checks.decimal.scale:
        raise _error(name, value, row, f"the int does not fit {checks.decimal} exactly")


def _integral_float(name: str, checks: _Checks, values: Sequence[Any], out: list[Any] | None, i: int,
                    value: Any, row: int):
    """Exact integral float for a declared integer, converted by value (never via an inferred double)."""
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")) or number != int(number):
        raise _error(name, value, row, "a float that is not integral cannot be declared integer; "
                                       "rounding is a conform rule")
    if checks.int_range is not None and not checks.int_range[0] <= int(number) <= checks.int_range[1]:
        raise _error(name, value, row, "the integral float is outside the declared integer type")
    if out is None:
        out = list(values)
    out[i] = int(number)
    return out


def _check_narrow_float(name: str, bits: int, value: Any, row: int) -> None:
    number = float(value)  # NumPy floating scalars are classified as floats and checked like Python floats
    if number != number or abs(number) == float("inf"):
        return
    fmt = "e" if bits == 16 else "f"
    try:
        exact = struct.unpack(fmt, struct.pack(fmt, number))[0] == number
    except OverflowError:
        exact = False
    if not exact:
        raise _error(name, value, row, f"a float is not exact in {bits} bits")


def _check_unit(name: str, checks: _Checks, family: str, value: Any, row: int) -> None:
    """A declared temporal unit must neither drop sub-unit precision nor overflow int64."""
    micro = value.microseconds if family == "duration" else value.microsecond
    if micro % checks.unit:
        raise _error(name, value, row, "the value has finer precision than the declared temporal unit")
    if checks.unit_name == "ns" and family in ("datetime", "datetime_aware", "duration"):
        try:
            delta = value if family == "duration" else (
                value.astimezone(_dt.timezone.utc).replace(tzinfo=None) if family == "datetime_aware" else value
            ) - _EPOCH
        except OverflowError:
            delta = None
        if delta is None or abs((delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds) > _NS_LIMIT_US:
            raise _error(name, value, row, "the value is outside the range of a nanosecond type")


def _mix(name: str, s: _Scan, why: str) -> PydataConstructionError:
    family, row = sorted(s.first.items(), key=lambda item: item[1])[1]
    kind = s.kind[family]
    return PydataConstructionError(
        f"column {name!r}: {why} {sorted(s.first)}; first conflicting value is {kind.__qualname__} at row {row}",
        column=name, python_type=kind, row=row,
    )


def _children(name: str, values: Sequence[Any], rows: Sequence[int] | None,
              size: int | None = None) -> tuple[list[Any], list[int]]:
    flat: list[Any] = []
    flat_rows: list[int] = []
    for i, value in enumerate(values):
        if value is not None:
            if size is not None and len(value) != size:
                raise _error(name, value, i if rows is None else rows[i],
                             f"the list has {len(value)} values; the declared type holds {size}")
            flat.extend(value)
            flat_rows.extend([i if rows is None else rows[i]] * len(value))
    return flat, flat_rows


def _entries(name: str, values: Sequence[Any], rows: Sequence[int] | None) -> tuple[list[Any], list[Any], list[int]]:
    """Keys, items and top-level rows of map values (mappings or sequences of ``(key, value)`` pairs)."""
    keys: list[Any] = []
    items: list[Any] = []
    entry_rows: list[int] = []
    for i, value in enumerate(values):
        if value is None:
            continue
        row = i if rows is None else rows[i]
        try:
            for key, item in (value.items() if isinstance(value, dict) else value):
                keys.append(key)
                items.append(item)
                entry_rows.append(row)
        except (TypeError, ValueError) as exc:
            raise _error(name, value, row, "a map value must be a mapping or a sequence of (key, value) pairs") from exc
    return keys, items, entry_rows


def _regroup(values: Sequence[Any], flat: Sequence[Any]) -> list[Any]:
    """Lists of ``values`` rebuilt from rewritten flat elements."""
    out: list[Any] = []
    position = 0
    for value in values:
        if value is None:
            out.append(None)
        else:
            out.append(list(flat[position:position + len(value)]))
            position += len(value)
    return out


def _keys(name: str, values: Sequence[Any], rows: Sequence[int] | None) -> dict[str, tuple[int, type]]:
    """Struct keys in first-seen order, each with the top-level row and container type of its first appearance."""
    keys: dict[str, tuple[int, type]] = {}
    for i, value in enumerate(values):
        if value is None:
            continue
        for key in value:
            if not isinstance(key, str):
                raise _error(name, key, i if rows is None else rows[i], "struct keys must be strings")
            keys.setdefault(key, (i if rows is None else rows[i], type(value)))
    return keys


def _field(values: Sequence[Any], key: str) -> list[Any]:
    return [None if value is None else value.get(key) for value in values]


def _restruct(values: Sequence[Any], columns: dict[str, Sequence[Any]]) -> list[Any]:
    """Dicts of ``values`` rebuilt from rewritten per-key columns (absent keys stay absent)."""
    out: list[Any] = []
    for i, value in enumerate(values):
        out.append(None if value is None else {key: columns[key][i] for key in value if key in columns})
    return out


def _decimal_type(name: str, s: _Scan) -> pa.DataType:
    whole = max(s.whole, len(str(max(s.hi, -s.lo)))) if "int" in s.first else s.whole
    precision = whole + s.scale
    if precision <= 38:
        return pa.decimal128(max(precision, 1), s.scale)
    if precision <= 76:
        return pa.decimal256(precision, s.scale)
    raise PydataConstructionError(
        f"column {name!r}: Decimal needs precision {precision}, above decimal256's 76",
        column=name, python_type=Decimal, row=s.first["decimal"],
    )


def _resolve(name: str, values: Sequence[Any], rows: Sequence[int] | None,
             declared: pa.DataType | None) -> tuple[pa.DataType, Sequence[Any]]:
    """Arrow type for a column (or nested stream) and the values to build it from.

    One scan collects evidence and, for a declared type, verifies exactness and rewrites integral
    floats. Raises ``_NotArrow`` for an undeclared unrepresentable value.
    """
    s = _scan(name, values, rows, declared.value_type if declared is not None and pa.types.is_dictionary(declared)
              else declared)  # a dictionary holds its values exactly as its value type does
    values = s.values
    families = set(s.first)
    if "object" in families:
        if declared is None:
            raise _NotArrow(s.enum, s.kind["object"], s.first["object"])
        raise PydataConstructionError(
            f"column {name!r}: a value Arrow cannot represent was given for a declared type "
            f"(first {s.kind['object'].__qualname__} at row {s.first['object']})",
            column=name, python_type=s.kind["object"], row=s.first["object"],
        )
    if not families:
        return (pa.null() if declared is None else declared), values
    if declared is not None:
        return _resolve_declared(name, s, values, rows, declared)
    if families == {"int", "float"}:
        if s.wide_row is not None:
            raise PydataConstructionError(
                f"column {name!r}: an int beyond 2^53 mixed with floats is not exact as double (row {s.wide_row})",
                column=name, python_type=int, row=s.wide_row,
            )
        return pa.float64(), values
    if families == {"decimal", "int"}:
        return _decimal_type(name, s), values
    if len(families) > 1:
        raise _mix(name, s, "mixed value types")
    (family,) = families
    return _infer(name, family, s, values, rows), values


def _numpy_type(s: _Scan, family: str) -> pa.DataType | None:
    dtypes = s.numpy.get(family)
    if dtypes and len(dtypes) == 1 and family not in s.native and family in ("int", "float", "bool"):
        dtype = next(iter(dtypes))
        return pa.from_numpy_dtype(dtype) if dtype.itemsize <= 8 else None
    return None


def _infer(name: str, family: str, s: _Scan, values: Sequence[Any], rows: Sequence[int] | None) -> pa.DataType:
    if family == "int":
        if s.big_row is not None:
            raise PydataConstructionError(
                f"column {name!r}: an int outside int64 needs a declared uint64 or Decimal (row {s.big_row})",
                column=name, python_type=int, row=s.big_row,
            )
        return _numpy_type(s, "int") or pa.int64()
    if family == "float":
        return _numpy_type(s, "float") or pa.float64()
    if family == "bool":
        return _numpy_type(s, "bool") or pa.bool_()
    if family == "str":
        return pa.large_string() if s.size > _OFFSET_LIMIT else pa.string()
    if family == "bytes":
        return pa.large_binary() if s.size > _OFFSET_LIMIT else pa.binary()
    if family == "decimal":
        return _decimal_type(name, s)
    if family == "date":
        return pa.date32()
    if family == "time":
        return pa.time64("us")
    if family == "duration":
        return pa.duration("us")
    if family == "datetime":
        return pa.timestamp("us")
    if family == "datetime_aware":
        unspellable = [item for zone, item in s.zones.items()
                       if isinstance(zone, _dt.timedelta) and zone % _dt.timedelta(minutes=1)]
        if unspellable:
            row, value = min(unspellable, key=lambda item: item[0])
            raise PydataConstructionError(
                f"column {name!r}: a UTC offset that is not whole minutes has no Arrow time zone spelling and is "
                f"never dropped (first {type(value).__qualname__} at row {row})",
                column=name, python_type=type(value), row=row,
            )
        if len(s.zones) > 1:
            row, value = sorted(s.zones.values(), key=lambda item: item[0])[1]
            raise PydataConstructionError(
                f"column {name!r}: several time zones need a declared tz-aware timestamp "
                f"(first {type(value).__qualname__} in a second zone at row {row})",
                column=name, python_type=type(value), row=row,
            )
        ((_, value),) = s.zones.values()
        try:
            return pa.timestamp("us", tz=pa.array([value]).type.tz)  # PyArrow's own spelling of the zone
        except _ARROW_ERRORS as exc:
            row = next(iter(s.zones.values()))[0]
            raise PydataConstructionError(
                f"column {name!r}: this UTC offset has no Arrow time zone spelling and is never dropped (row {row})",
                column=name, python_type=type(value), row=row,
            ) from exc
    if family == "np_time":
        dtypes = s.numpy["np_time"]
        if len(dtypes) > 1:
            row = sorted(dtypes.values())[1]
            raise PydataConstructionError(
                f"column {name!r}: mixed numpy time units {sorted(map(str, dtypes))} (first different unit at row {row})",
                column=name, python_type=s.kind["np_time"], row=row,
            )
        return pa.from_numpy_dtype(next(iter(dtypes)))
    if family == "list":
        flat, flat_rows = _children(name, values, rows)
        child, _ = _resolve(f"{name}[]", flat, flat_rows, None)
        return pa.list_(child)
    if family == "struct":
        fields = []
        for key in _keys(name, values, rows):
            child, _ = _resolve(f"{name}.{key}", _field(values, key), rows, None)
            fields.append(pa.field(key, child))
        return pa.struct(fields)
    raise AssertionError(family)


def _allowed_families(t: pa.DataType) -> set[str] | None:
    """Value families a declared type holds exactly; None leaves the check to PyArrow."""
    kinds = pa.types
    if kinds.is_integer(t) or kinds.is_floating(t):
        return {"int", "float"}
    if kinds.is_boolean(t):
        return {"bool"}
    if kinds.is_string(t) or kinds.is_large_string(t):
        return {"str"}
    if kinds.is_binary(t) or kinds.is_large_binary(t) or kinds.is_fixed_size_binary(t):
        return {"bytes"}
    if kinds.is_decimal(t):
        return {"decimal", "int"}
    if kinds.is_date(t):
        return {"date"}
    if kinds.is_time(t):
        return {"time"}
    if kinds.is_duration(t):
        return {"duration"}
    if kinds.is_timestamp(t):
        return {"datetime_aware"} if t.tz else {"datetime"}
    if kinds.is_list(t) or kinds.is_large_list(t) or kinds.is_fixed_size_list(t):
        return {"list"}
    if kinds.is_struct(t):
        return {"struct"}
    if kinds.is_map(t):
        return {"struct", "list"}  # a mapping, or a sequence of (key, value) pairs
    if kinds.is_dictionary(t):
        return _allowed_families(t.value_type)
    if kinds.is_null(t):
        return set()
    return None


def _resolve_declared(name: str, s: _Scan, values: Sequence[Any], rows: Sequence[int] | None,
                      t: pa.DataType) -> tuple[pa.DataType, Sequence[Any]]:
    kinds = pa.types
    if kinds.is_dictionary(t):
        _, values = _resolve_declared(name, s, values, rows, t.value_type)
    elif kinds.is_list(t) or kinds.is_large_list(t) or kinds.is_fixed_size_list(t):
        flat, flat_rows = _children(name, values, rows, t.list_size if kinds.is_fixed_size_list(t) else None)
        _, rewritten = _resolve(f"{name}[]", flat, flat_rows, t.value_type)
        if rewritten is not flat:
            values = _regroup(values, rewritten)
    elif kinds.is_map(t):
        keys, items, entry_rows = _entries(name, values, rows)
        _, new_keys = _resolve(f"{name}[key]", keys, entry_rows, t.key_type)
        _, new_items = _resolve(f"{name}[value]", items, entry_rows, t.item_type)
        if new_keys is not keys or new_items is not items:
            values = _regroup(values, list(zip(new_keys, new_items)))
    elif kinds.is_struct(t):
        known = {t.field(i).name: t.field(i).type for i in range(t.num_fields)}
        for key, (row, container) in _keys(name, values, rows).items():
            if key not in known:
                raise PydataConstructionError(
                    f"column {name!r}: key {key!r} is not in the declared struct (first {container.__qualname__} "
                    f"at row {row})", column=name, python_type=container, row=row,
                )
        rewritten_columns, changed = {}, False
        for key, child in known.items():
            column = _field(values, key)
            _, new = _resolve(f"{name}.{key}", column, rows, child)
            rewritten_columns[key] = new
            changed = changed or new is not column
        if changed:
            values = _restruct(values, rewritten_columns)
    return t, values


def _build(name: str, values: Sequence[Any], t: pa.DataType) -> pa.Array:
    try:
        return pa.array(values, type=t)
    except _ARROW_ERRORS as exc:  # anything the scan could not pre-check: typed, without a row
        raise PydataConstructionError(f"column {name!r}: {exc}", column=name) from exc


def build_column(name: str, values: Sequence[Any], declared: pa.DataType | None = None,
                 fallback: pa.DataType | None = None, *, allow_objects: bool = True) -> pa.Array | ObjectColumn:
    """One Arrow array for ``values`` (or an ObjectColumn when Arrow cannot hold them).

    ``declared`` constrains the column exactly. ``fallback`` types a column that has no
    non-null value and is otherwise untyped.
    """
    values = values if isinstance(values, list) else list(values)
    try:
        t, values = _resolve(name, values, None, declared)
    except _NotArrow as signal:
        if not allow_objects:
            raise PydataConstructionError(
                f"column {name!r} holds values Arrow cannot represent (UUID, Path, Enum, objects, "
                f"time-zone-aware time); first {signal.kind.__qualname__} at row {signal.row}",
                column=name, python_type=signal.kind, row=signal.row,
            ) from None
        return ObjectColumn(values, signal.enum)
    if fallback is not None and declared is None and pa.types.is_null(t):
        t = fallback
    return _build(name, values, t)


def polars_frame(table: pa.Table) -> "pl.DataFrame":
    """Eager Polars frame of an Arrow table, through the Polars family import."""
    from mountainash.core.constants import CONST_BACKEND
    from mountainash.relations.core.execution.location import ExecutionLocation
    from mountainash.relations.core.materialization import ExecutionForm
    from mountainash.relations.core.relation_protocols.relsys_base import get_relation_system

    location = ExecutionLocation(CONST_BACKEND.POLARS, "polars", ExecutionForm.EAGER, "bound")
    return get_relation_system(CONST_BACKEND.POLARS)().import_into(table, location=location).value


def _object_series(name: str, values: list[Any], enum_members: bool) -> "pl.Series":
    """A Polars Object series holding exactly ``values``.

    Polars' list constructor unwraps ``Enum`` members to their values (and fails on a leading
    None beside one), so a column holding members is handed over as a NumPy object array.
    """
    import polars as pl

    if enum_members:
        from mountainash.core.lazy_imports import import_numpy

        holder = import_numpy().empty(len(values), dtype=object)
        for position, value in enumerate(values):
            holder[position] = value
        return pl.Series(name, holder, dtype=pl.Object)
    return pl.Series(name, values, dtype=pl.Object)


def build_table(columns: Mapping[str, Sequence[Any]], num_rows: int,
                declared: Mapping[str, pa.DataType] | None = None,
                fallback: Mapping[str, pa.DataType] | None = None, *,
                allow_objects: bool = True) -> "pa.Table | pl.DataFrame":
    """Arrow table of ``columns``; a Polars frame when any column holds Arrow-unrepresentable objects.

    ``num_rows`` is explicit because a table with no columns can still have rows
    (``[{}]`` and ``()`` are one row with no columns).
    """
    declared, fallback = declared or {}, fallback or {}
    if not columns and num_rows == 0 and declared:  # typed zero-length columns; `()` and `[{}]` have a row
        columns = {name: [] for name in declared}
    arrays: dict[str, pa.Array] = {}
    objects: dict[str, ObjectColumn] = {}
    for name, values in columns.items():
        if len(values) != num_rows:
            raise PydataConstructionError(
                f"column {name!r} has {len(values)} values; expected {num_rows}", column=name)
        built = build_column(name, values, declared.get(name), fallback.get(name), allow_objects=allow_objects)
        if isinstance(built, ObjectColumn):
            objects[name] = built
        else:
            arrays[name] = built
    if not columns:
        return pa.Table.from_struct_array(pa.array([{}] * num_rows, type=pa.struct([])))
    if not objects:
        return pa.table(arrays)
    import polars as pl

    frame = polars_frame(pa.table(arrays)) if arrays else None
    for position, name in enumerate(columns):
        if name in objects:
            series = _object_series(name, objects[name].values, objects[name].enum)
            frame = pl.DataFrame([series]) if frame is None else frame.insert_column(position, series)
    return frame


def rows_to_columns(rows: Sequence[Mapping[str, Any]]) -> tuple[dict[str, list[Any]], int]:
    """Columns of row mappings: every key any row carries, in first-seen order; absent keys are None."""
    names: dict[str, None] = {}
    for row in rows:
        for key in row:
            if not isinstance(key, str):
                raise PydataConstructionError(
                    f"column names must be strings; got {type(key).__qualname__}", python_type=type(key))
            names.setdefault(key, None)
    return {name: [row.get(name) for row in rows] for name in names}, len(rows)
