"""Ibis ScalarDatetimeExpressionProtocol implementation.

Implements datetime operations for the Ibis backend.
"""

from __future__ import annotations

from mountainash.expressions.core.datetime_components import (
    BooleanComponent,
    CALENDAR_COMPONENTS,
    DatetimeComponent,
)
from typing import Any, TYPE_CHECKING

import ibis
import ibis.expr.datatypes as dt

from mountainash.core.types import BackendCapabilityError
from mountainash.expressions.core.expression_system.function_keys.enums import (
    FKEY_MOUNTAINASH_SCALAR_DATETIME,
    FKEY_SUBSTRAIT_SCALAR_DATETIME,
)
from ..base import IbisBaseExpressionSystem
from mountainash.expressions.core.expression_protocols.expression_systems.substrait import SubstraitScalarDatetimeExpressionSystemProtocol

if TYPE_CHECKING:
    from mountainash.core.types import IbisValueExpr

_LOCAL_TIMESTAMP_UNSUPPORTED = (
    "local_timestamp is not supported on ibis — it yields the UTC wall clock, "
    "not the target zone wall clock; see capabilities/datetime/value_classes_substrait.py"
)

# round_temporal's in-scope units (v1): YEAR/MONTH/WEEK are declared
# UNSUPPORTED there (ambiguous fixed-duration length) -- round_calendar
# covers all nine.
_ROUND_TEMPORAL_UNITS = frozenset(
    {"DAY", "HOUR", "MINUTE", "SECOND", "MILLISECOND", "MICROSECOND"}
)

# Substrait canonical unit name -> ibis.interval()/TimestampValue.bucket()
# plural kwarg. x.truncate(unit) accepts the canonical uppercase name
# directly (verified against ibis 12.0.0/duckdb) so no translation is
# needed there.
_IBIS_INTERVAL_KWARGS = {
    "YEAR": "years", "MONTH": "months", "WEEK": "weeks", "DAY": "days",
    "HOUR": "hours", "MINUTE": "minutes", "SECOND": "seconds",
    "MILLISECOND": "milliseconds", "MICROSECOND": "microseconds",
}


def _round_datetime(x: IbisValueExpr, rounding: str, unit: str, multiple: int) -> IbisValueExpr:
    """Shared round_temporal/round_calendar implementation.

    x.truncate(unit) gives FLOOR at multiple=1. For multiple>1,
    TimestampValue.bucket(**{kwarg: multiple}) buckets from the UNIX epoch
    (ibis has no per-op origin parameter honored here; v1 never supplies a
    custom origin). CEIL/tie modes are hand-rolled: ibis rejects Polars-style
    combined multiplier truncate strings (SignatureValidationError, verified
    2026-08-16) and has no native round/ceil primitive at all.
    """
    kwarg = _IBIS_INTERVAL_KWARGS[unit]
    floor = x.truncate(unit) if multiple == 1 else x.bucket(**{kwarg: multiple})
    if rounding == "FLOOR":
        return floor
    ceiling = (floor == x).ifelse(x, floor + ibis.interval(**{kwarg: multiple}))
    if rounding == "CEIL":
        return ceiling
    diff_down = x.epoch_seconds().cast("int64") - floor.epoch_seconds().cast("int64")
    diff_up = ceiling.epoch_seconds().cast("int64") - x.epoch_seconds().cast("int64")
    if rounding == "ROUND_TIE_UP":
        return (diff_up <= diff_down).ifelse(ceiling, floor)
    # ROUND_TIE_DOWN: nearest, tying to the earlier point on equidistance.
    return (diff_down <= diff_up).ifelse(floor, ceiling)


class SubstraitIbisScalarDatetimeExpressionSystem(IbisBaseExpressionSystem, SubstraitScalarDatetimeExpressionSystemProtocol["IbisValueExpr"]):
    """Ibis implementation of ScalarDatetimeExpressionProtocol.

    Implements core datetime methods:
    - extract: Extract datetime components
    - extract_boolean: Extract boolean datetime properties

    Plus convenience methods for common operations.
    """

    # =========================================================================
    # Core Extraction Methods
    # =========================================================================

    def extract(
        self,
        x: IbisValueExpr,
        /,
        component: str,
        indexing: str = None,
        timezone: str = None,
    ) -> IbisValueExpr:
        """Extract a date/time component (Substrait: extract).

        Explicit timezone conversion is unavailable on Ibis.
        """
        if timezone is not None:
            raise BackendCapabilityError(
                "Ibis cannot apply a timezone before datetime extraction.",
                backend=self.BACKEND_NAME,
                function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.EXTRACT,
            )
        comp = component.value if isinstance(component, DatetimeComponent) else str(component).upper()

        component_map = {
            "YEAR": lambda e: e.year(),
            "ISO_YEAR": lambda e: e.iso_year(),
            "QUARTER": lambda e: e.quarter(),
            "MONTH": lambda e: e.month(),
            "DAY": lambda e: e.day(),
            "DAY_OF_YEAR": lambda e: e.day_of_year(),
            "MONDAY_DAY_OF_WEEK": lambda e: e.day_of_week.index() + ibis.literal(1),
            "SUNDAY_DAY_OF_WEEK": lambda e: (e.day_of_week.index() + ibis.literal(1)) % ibis.literal(7) + ibis.literal(1),
            "ISO_WEEK": lambda e: e.week_of_year(),
            "HOUR": lambda e: e.hour(),
            "MINUTE": lambda e: e.minute(),
            "SECOND": lambda e: e.second(),
            "MILLISECOND": lambda e: e.millisecond(),
            "MICROSECOND": lambda e: e.microsecond() % ibis.literal(1000),
            "SUBSECOND": lambda e: e.microsecond(),
            "UNIX_TIME": lambda e: e.epoch_seconds(),
        }

        if comp not in component_map:
            raise BackendCapabilityError(
                f"extract component {comp!r} is not supported on ibis",
                backend=self.BACKEND_NAME,
                function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.EXTRACT,
            )

        result = component_map[comp](x)
        if indexing == "ZERO" and comp in CALENDAR_COMPONENTS:
            result = result - ibis.literal(1)
        return result

    def extract_boolean(
        self,
        x: IbisValueExpr,
        /,
        component: str,
        timezone: str = None,
    ) -> IbisValueExpr:
        """Extract a boolean date/time component (Substrait: extract_boolean)."""
        if timezone is not None:
            raise BackendCapabilityError(
                "Ibis cannot apply a timezone before boolean datetime extraction.",
                backend=self.BACKEND_NAME,
                function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.EXTRACT_BOOLEAN,
            )
        comp = component.value if isinstance(component, BooleanComponent) else str(component).upper()

        if comp == "IS_LEAP_YEAR":
            year = x.year()
            return ((year % ibis.literal(4) == ibis.literal(0)) &
                    (year % ibis.literal(100) != ibis.literal(0))) | (year % ibis.literal(400) == ibis.literal(0))

        raise BackendCapabilityError(
            f"extract_boolean component {comp!r} is not supported on ibis",
            backend=self.BACKEND_NAME,
            function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.EXTRACT_BOOLEAN,
        )



    # =========================================================================
    # Substrait Interval Operations
    # =========================================================================

    def add(
        self,
        x: IbisValueExpr,
        y: IbisValueExpr,
        /,
    ) -> IbisValueExpr:
        """Add an interval to a date/time value.

        Args:
            x: Datetime expression.
            y: Interval/duration to add.

        Returns:
            Datetime with interval added.
        """
        x, y = self._lift_deferred(x, y)
        return x + y

    def subtract(
        self,
        x: IbisValueExpr,
        y: IbisValueExpr,
        /,
    ) -> IbisValueExpr:
        """Subtract an interval from a date/time value.

        Args:
            x: Datetime expression.
            y: Interval/duration to subtract.

        Returns:
            Datetime with interval subtracted.
        """
        x, y = self._lift_deferred(x, y)
        return x - y

    def multiply(
        self,
        x: IbisValueExpr,
        y: IbisValueExpr,
        /,
    ) -> IbisValueExpr:
        """Multiply an interval by an integral number.

        Args:
            x: Interval/duration expression.
            y: Multiplier.

        Returns:
            Scaled interval.
        """
        x, y = self._lift_deferred(x, y)
        return x * y

    def add_intervals(
        self,
        x: IbisValueExpr,
        y: IbisValueExpr,
        /,
    ) -> IbisValueExpr:
        """Add two intervals together.

        Args:
            x: First interval.
            y: Second interval.

        Returns:
            Combined interval.
        """
        x, y = self._lift_deferred(x, y)
        return x + y

    # =========================================================================
    # Substrait Datetime Comparisons
    # =========================================================================

    def lt(
        self,
        x: IbisValueExpr,
        y: IbisValueExpr,
        /
    ) -> IbisValueExpr:
        """Less than comparison for datetime/interval.

        Args:
            x: First datetime/interval.
            y: Second datetime/interval.

        Returns:
            Boolean expression.
        """
        return x < y

    def lte(
        self,
        x: IbisValueExpr,
        y: IbisValueExpr,
        /,
    ) -> IbisValueExpr:
        """Less than or equal comparison for datetime/interval.

        Args:
            x: First datetime/interval.
            y: Second datetime/interval.

        Returns:
            Boolean expression.
        """
        return x <= y

    def gt(
        self,
        x: IbisValueExpr,
        y: IbisValueExpr,
        /,
    ) -> IbisValueExpr:
        """Greater than comparison for datetime/interval.

        Args:
            x: First datetime/interval.
            y: Second datetime/interval.

        Returns:
            Boolean expression.
        """
        return x > y

    def gte(
        self,
        x: IbisValueExpr,
        y: IbisValueExpr,
        /,
    ) -> IbisValueExpr:
        """Greater than or equal comparison for datetime/interval.

        Args:
            x: First datetime/interval.
            y: Second datetime/interval.

        Returns:
            Boolean expression.
        """
        return x >= y

    # =========================================================================
    # Substrait Timezone Operations
    # =========================================================================


    def assume_timezone(
        self,
        x: IbisValueExpr,
        /,
        timezone: str,
    ) -> IbisValueExpr:
        """Reject timezone attachment because Ibis has no equivalent lowering.

        Args:
            x: Datetime expression (timezone-naive).
            timezone: Timezone to assume (IANA format).

        Raises:
            BackendCapabilityError: Ibis cannot attach a timezone without
                changing the instant.
        """
        raise BackendCapabilityError(
            "Ibis does not implement timezone attachment for assume_timezone.",
            backend=self.BACKEND_NAME,
            function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.ASSUME_TIMEZONE,
        )

    def local_timestamp(
        self,
        x: IbisValueExpr,
        /,
        timezone: str,
    ) -> IbisValueExpr:
        """Convert UTC-relative timestamp_tz to local timestamp.

        Declared UNSUPPORTED on ibis (see
        capabilities/datetime/value_classes_substrait.py) -- the capability gate
        raises before this method is reached. The raise here is defence in depth.
        """
        raise BackendCapabilityError(
            _LOCAL_TIMESTAMP_UNSUPPORTED,
            backend="ibis",
            function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.LOCAL_TIMESTAMP,
        )

    # =========================================================================
    # Substrait Parsing Operations
    # =========================================================================

    def strptime_time(
        self,
        x: IbisValueExpr,
        /,
        format: str,
        failure_behavior: str = "throw",
    ) -> IbisValueExpr:
        return x.cast("time")

    def strptime_date(
        self,
        x: IbisValueExpr,
        /,
        format: str,
        failure_behavior: str = "throw",
    ) -> IbisValueExpr:
        """Parse a formatted date when the selected Ibis dialect supports it.

        Raises:
            BackendCapabilityError: Null-on-failure parsing is unavailable, or
                Ibis SQLite cannot compile formatted date parsing.
        """
        if failure_behavior == "null":
            raise BackendCapabilityError(
                "Ibis formatted date parsing does not implement failure_behavior='null'.",
                backend=self.BACKEND_NAME,
                function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.STRPTIME_DATE,
            )
        if self.dialect == "ibis-sqlite":
            raise BackendCapabilityError(
                "Ibis SQLite cannot compile formatted date parsing.",
                backend=self.BACKEND_NAME,
                function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.STRPTIME_DATE,
            )
        return x.as_date(format)

    def strptime_timestamp(
        self,
        x: IbisValueExpr,
        /,
        format: str,
        timezone: str = None,
        failure_behavior: str = "throw",
    ) -> IbisValueExpr:
        """Parse a formatted timestamp when the selected Ibis dialect supports it.

        Raises:
            BackendCapabilityError: Null-on-failure parsing, timezone attachment,
                or Ibis SQLite formatted timestamp parsing is unavailable.
        """
        if failure_behavior == "null":
            raise BackendCapabilityError(
                "Ibis formatted timestamp parsing does not implement "
                "failure_behavior='null'.",
                backend=self.BACKEND_NAME,
                function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.STRPTIME_TIMESTAMP,
            )
        if timezone is not None:
            raise BackendCapabilityError(
                "Ibis formatted timestamp parsing does not implement timezone attachment.",
                backend=self.BACKEND_NAME,
                function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.STRPTIME_TIMESTAMP,
            )
        if self.dialect == "ibis-sqlite":
            raise BackendCapabilityError(
                "Ibis SQLite cannot compile formatted timestamp parsing.",
                backend=self.BACKEND_NAME,
                function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.STRPTIME_TIMESTAMP,
            )
        return x.as_timestamp(format).cast("timestamp")
    def parse_default(
        self,
        x: IbisValueExpr,
        /,
        failure_behavior: str = "throw",
        time_unit: str = "us",
    ) -> IbisValueExpr:
        """Strict ISO ``YYYY-MM-DDTHH:MM:SS[.f...][Z|+-HH:MM]``; offsets normalise to UTC naive.

        DuckDB's own CAST is lenient (date-only, space separator), so a native regex guard enforces the
        contract; the engine cast then parses (and rejects impossible dates). SQLite is a declared refusal.
        """
        from mountainash.core.constants import INVALID_DATETIME_SENTINEL, STRICT_DEFAULT_DATETIME_PATTERN

        guard = x.re_search(STRICT_DEFAULT_DATETIME_PATTERN)
        # Microsecond targets parse at microsecond precision (no ns intermediate: it limits the range to
        # 1677-2262); the fraction is cut to six digits first because the engine cast would round it.
        source = x if time_unit == "ns" else x.re_replace(r"(\.[0-9]{6})[0-9]+", r"\1")
        if failure_behavior == "null":
            checked = ibis.cases((guard, source), else_=ibis.null().cast("string"))
        else:
            checked = ibis.cases((guard | x.isnull(), source), else_=ibis.literal(INVALID_DATETIME_SENTINEL))
        convert = (lambda value, target: value.try_cast(target)) if failure_behavior == "null" else (
            lambda value, target: value.cast(target)
        )
        if time_unit == "ns":
            return convert(checked, "timestamp(9)")
        # The engine's plain TIMESTAMP cast drops an offset; TIMESTAMPTZ applies it, and DuckDB's own
        # ``timezone('UTC', ...)`` yields the UTC wall time. Offset-less text is not session-zone shifted.
        @ibis.udf.scalar.builtin(name="timezone")
        def utc_wall_time(zone: str, value: dt.Timestamp(timezone="UTC")) -> dt.Timestamp(): ...

        has_offset = checked.re_search(r"(?:Z|[+-][0-9]{2}:[0-9]{2})$")
        return ibis.cases(
            (has_offset, utc_wall_time("UTC", convert(checked, dt.Timestamp(timezone="UTC")))),
            else_=convert(checked, "timestamp"),
        )

    def parse_datetime_default(
        self,
        x: IbisValueExpr,
        /,
        failure_behavior: str = "throw",
        time_unit: str = "us",
    ) -> IbisValueExpr:
        return self.parse_default(x, failure_behavior=failure_behavior, time_unit=time_unit)

    def parse_xsd_duration(
        self,
        x: IbisValueExpr,
        /,
        failure_behavior: str = "throw",
    ) -> IbisValueExpr:
        if self.dialect == "ibis-sqlite" and failure_behavior == "throw":
            raise BackendCapabilityError(
                "SQLite XSD duration parsing cannot raise for invalid lexicals; null mode is supported.",
                backend=self.BACKEND_NAME,
                function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.PARSE_XSD_DURATION,
            )
        if failure_behavior in {"null", "throw"}:
            valid = x.re_search(r"^-?P(?:[0-9]+Y)?(?:[0-9]+M)?(?:[0-9]+D)?(?:T(?:[0-9]+H)?(?:[0-9]+M)?(?:(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)S)?)?$")
            valid = valid & ~x.isin(["P", "-P", "PT", "-PT"]) & ~x.re_search(r"T$")
            return valid.ifelse(x, None)

    def parse_xsd_partial_date(
        self,
        x: IbisValueExpr,
        /,
        kind: str,
        failure_behavior: str = "throw",
    ) -> IbisValueExpr:
        if self.dialect == "ibis-sqlite" and failure_behavior == "throw":
            raise BackendCapabilityError(
                "SQLite XSD partial-date parsing cannot raise for invalid lexicals; null mode is supported.",
                backend=self.BACKEND_NAME,
                function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.PARSE_XSD_PARTIAL_DATE,
            )
        if failure_behavior in {"null", "throw"}:
            pattern = r"^(?:[0-9]{4}|[1-9][0-9]{4,}|-[0-9]{4}|-[1-9][0-9]{4,})"
            if kind == "yearmonth":
                pattern += r"-(?:0[1-9]|1[0-2])"
            pattern += r"(?:Z|[+-](?:0[0-9]|1[0-4]):[0-5][0-9])?$"
            valid = x.re_search(pattern) & ~x.re_search(r"^-0000")
            valid = valid & ~x.re_search(r"[+-]14:(?:0[1-9]|[1-5][0-9])$")
            return valid.ifelse(x, None)
        return x
    def parse_temporal_any(
        self,
        x: IbisValueExpr,
        /,
        kind: str,
        failure_behavior: str = "throw",
    ) -> IbisValueExpr:
        """Reject arbitrary temporal parsing because Ibis has no lowering.

        Raises:
            BackendCapabilityError: Ibis cannot parse the requested temporal kind
                without an explicit format.
        """
        raise BackendCapabilityError(
            "Ibis does not implement arbitrary temporal parsing.",
            backend=self.BACKEND_NAME,
            function_key=FKEY_MOUNTAINASH_SCALAR_DATETIME.PARSE_TEMPORAL_ANY,
        )


    # =========================================================================
    # Formatting Methods
    # =========================================================================

    def strftime(
        self,
        x: IbisValueExpr,
        /,
        format: str,
    ) -> IbisValueExpr:
        """Format datetime as string.

        Args:
            x: Datetime expression.
            format: strftime format string.

        Returns:
            Formatted string.
        """
        return x.strftime(format)


    # =========================================================================
    # Substrait Rounding Operations
    # =========================================================================

    def round_temporal(
        self,
        x: IbisValueExpr,
        /,
        rounding: str,
        unit: str,
        multiple: int = 1,
        origin: Any = None,
    ) -> IbisValueExpr:
        """Round datetime to a multiple of a fixed-duration time unit.

        Args:
            x: Datetime expression.
            rounding: FLOOR, CEIL, ROUND_TIE_DOWN, or ROUND_TIE_UP.
            unit: One of DAY, HOUR, MINUTE, SECOND, MILLISECOND, MICROSECOND.
                YEAR/MONTH/WEEK are declared UNSUPPORTED here (ambiguous
                fixed-duration length; see capabilities/datetime/rounding.py)
                -- the raise below is defence in depth.
            multiple: Positive multiplier on unit. Defaults to 1.
            origin: Never non-None here -- the API builder rejects it at
                build time (v1 scope).

        Returns:
            Rounded datetime.
        """
        if unit not in _ROUND_TEMPORAL_UNITS:
            raise BackendCapabilityError(
                f"round_temporal unit={unit!r} is not supported -- fixed-duration "
                "rounding is ambiguous for YEAR/MONTH/WEEK; use round_calendar",
                backend="ibis",
                function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.ROUND_TEMPORAL,
            )
        if self.dialect == "ibis-sqlite" and (unit != "DAY" or multiple != 1):
            raise BackendCapabilityError(
                "Ibis SQLite supports fixed-duration rounding only to a single day.",
                backend="ibis",
                function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.ROUND_TEMPORAL,
            )
        return _round_datetime(x, rounding, unit, multiple)

    def round_calendar(
        self,
        x: IbisValueExpr,
        /,
        rounding: str,
        unit: str,
        multiple: int = 1,
        origin: Any = None,
    ) -> IbisValueExpr:
        """Round datetime to a multiple of a calendar time unit.

        All nine Substrait units are in scope (calendar rounding is
        unambiguous for every one, unlike round_temporal).

        Args:
            x: Datetime expression.
            rounding: FLOOR, CEIL, ROUND_TIE_DOWN, or ROUND_TIE_UP.
            unit: YEAR, MONTH, WEEK, DAY, HOUR, MINUTE, SECOND, MILLISECOND,
                or MICROSECOND.
            multiple: Positive multiplier on unit. Defaults to 1.
            origin: Never non-None here -- the API builder rejects it at
                build time (v1 scope).

        Returns:
            Rounded datetime.
        """
        if self.dialect == "ibis-sqlite" and (
            unit not in ("DAY", "WEEK", "MONTH", "YEAR") or multiple != 1
        ):
            raise BackendCapabilityError(
                "Ibis SQLite supports calendar rounding only to a single day, week, month, or year.",
                backend="ibis",
                function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.ROUND_CALENDAR,
            )
        if self.dialect == "ibis-polars" and unit in ("MONTH", "YEAR") and rounding != "FLOOR":
            raise BackendCapabilityError(
                "Ibis Polars cannot add calendar intervals for month/year ceil or nearest rounding; floor is supported.",
                backend="ibis",
                function_key=FKEY_SUBSTRAIT_SCALAR_DATETIME.ROUND_CALENDAR,
            )
        return _round_datetime(x, rounding, unit, multiple)
