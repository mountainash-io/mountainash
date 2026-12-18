# Changelog

## Unreleased — 2026-12-18 (one-sided trims, backlog 453)

### Fixed
- `ltrim`, `rtrim`, `strip_chars_start` and `strip_chars_end` removed characters from both ends on pandas and the four Narwhals routes (`"-0".str.ltrim("0")` gave `"-"`). They now trim only the requested side on all nine routes, with or without a character set.

## Unreleased — 2026-12-17

### Changed
- Internal mountainash dependencies now declare floors without upper caps, effective with the next release; existing published metadata is unchanged.

## Unreleased — 2026-12-14 (text to integer casts, backlog 443, 444)

### Breaking
- `conform` of text to INTEGER is a lexical integer (`[+-]?[0-9]+`) within the declared width on all nine routes. `" 2 "` (accepted on pandas, DuckDB and SQLite), `"1.5"` (became `2` on DuckDB and `1` on SQLite), `"1e3"`, `"0x10"`, `"1_000"`, `"2.0"` and junk now raise the new `InvalidTextConversionError`; a numeral outside the width raises `IntegerOverflowConversionError`. Under `discard_value` / `discard_row` the value is null / the row is dropped, now also on pandas, the four Narwhals routes and Ibis-SQLite (which have no null-on-failure cast and used to refuse the policy for text to integer). A declared `rounding` does not apply to text.
- Float to integer overflow and non-finite values (including ±inf and `2**63`), narrow declared widths (`i8`, `i16`, `i32`, unsigned) and integer to integer narrowing raise `IntegerOverflowConversionError` on every route. pandas, Narwhals-pandas and Ibis-SQLite no longer saturate (`1e20` became `9223372036854775807`) or wrap; the other routes raised an engine error. Under `discard_value` / `discard_row` the value is null / the row dropped.
- Text to NUMBER with surrounding ASCII whitespace is rejected with `InvalidTextConversionError` (DuckDB and SQLite accepted `" 2.5"`). Under `discard_*` the value is null / the row dropped on the routes that already support text to NUMBER discard (Polars, Polars-lazy, DuckDB); the others keep their existing refusal.
- Default-format text to DATE is strict `YYYY-MM-DD` and calendar-valid on all nine routes: `"2026-02-30"` (SQLite rolled it over to `2026-03-02`), `"2026-1-2"` (accepted by several routes), `"2026/01/02"`, `"2026-01-02T00:00:00"` and padded dates raise `InvalidTextConversionError` (null / dropped under `discard_*`, now on every route).
- A validation run over a conformed relation now evaluates the conform's value checks when it prepares the source, so a failing value is never validated as its in-range stand-in.

### Added
- `IntegerOverflowConversionError` and `InvalidTextConversionError` in `mountainash.conform` (messages name the field and target, never the value).

### Known limits
- Leading zeros do not count toward the range (`"000000000000000000009"` is `9`), up to 100 characters after the optional sign; a longer numeral is classified out of range (`IntegerOverflowConversionError`). Text longer than 20 characters after the optional sign whose characters before the last 20 are not all zeros is also classified out of range, even if those characters are junk.
- An unsigned source column above the signed range (UInt64 `2**63` to INTEGER) raises `IntegerOverflowConversionError` like any other narrowing; Ibis-SQLite cannot read an unsigned 64-bit or 8-bit source column at all.
- Text to NUMBER discard stays on Polars, Polars-lazy and DuckDB; the other six routes keep their refusal (backlog 454). Embedded NUL and Unicode whitespace are not handled; nested list/struct members and DECIMAL targets are unchanged.
- Numpy-backed pandas routes still raise on a null reaching an integer cast (backlog 445).
## Unreleased — 2026-12-14 (Decimal round refusal, backlog 441)

### Breaking
- `round` of a DIRECT Decimal operand on `pandas`, `narwhals-pandas` and `narwhals-pyarrow` with `pyarrow>=26.0.0` now raises `BackendCapabilityError` at compile time, naming Polars and Ibis as the alternatives. A direct operand is a column (also through `.alias`), a typed Decimal literal or an explicit cast to Decimal. Arrow's decimal round kernel loses the overflow status, so `Decimal(2,1)` `[9.5, 1.0].round(0)` silently returned `[0.0, 1.0]`. A valid Decimal round is refused too, since the check is by type, not by value.
- Migration: round a Decimal on a Polars or Ibis route, or `cast("fp64")` then `round`. `CapabilityPolicy.trusted()` switches the gate off (the native kernel then runs and can return the wrong value).

### Known limits recorded
- **Computed Decimal expressions are not refused** (owner decision): `(a + b).round(0)`, `abs(d).round(0)` and the like are never inferred, so a computed Decimal that keeps the column's precision can still hit the Arrow carry bug on the three routes. Float and integer `round`, direct or computed, are unchanged.

## Unreleased — 2026-12-12 (bare strings in column positions, backlog 402)

### Breaking
- A bare Python `str` is now refused with `BareStringArgumentError` in every position where Polars reads a bare string as a column name, instead of being read as a string literal. `ma.when(c).then("A").otherwise("B")` returned `['B', 'A', 'B']` while Polars reads columns `A` and `B`, and `ma.coalesce("s", "A")` returned the literal `'s'` on every row; both now raise, naming `ma.col("A")` for the column and `ma.lit("A")` for the string. The refused positions are the branches and condition of `when`/`then`/`otherwise`, `coalesce`, `greatest`/`least` and the `*_horizontal` functions (functions and methods), the other operand of the arithmetic and logical operators (`- * / // % ** & | ^`, in either order) and `between`/`clip`/`is_close`, `log`/`atan2`, window offsets, and the numeric or column arguments of string, list and datetime methods; see "Bare strings: column or literal" in chapter 4. Literal positions are unchanged (`fill_null("A")`, comparisons, `+`, `is_in`, string patterns and affixes). Numbers, booleans, `None`, dates and decimals are never refused. Several of these returned a silent wrong value before (`ma.sum_horizontal("a", "b")` gave `'ab'`, `col.str.concat("t")` concatenated the literal, `col.atan2("b")` gave NULL). Also new: `"f" & col`, `"f" | col` and `"f" ^ col` now route to the refusal, and `True & col`, `False | col`, `True ^ col` work as in Polars (the reflected logical operators did not exist).
- Migration: wrap every string value in `ma.lit("A")` and every column name in `ma.col("A")`. `mountainash-rules` already does.

### Added
- `BareStringArgumentError` in `mountainash.exceptions` (a `MountainashError` and a `TypeError`) with `function`, `argument` and `value`.

### Docs
- The FAQ divergence list no longer names `remove()` and `sum_horizontal()` (both fixed earlier) and describes the refusal; chapter 4 gains "Bare strings: column or literal".

## Unreleased — 2026-12-11 (result protection outside conform, backlog 408)

### Fixed
- Invalid XSD duration and partial-date lexicals no longer become NULL silently under the default throw policy when a relation `select` or `with_columns` materialises them. pandas, Narwhals pandas/polars/lazy/pyarrow and Ibis DuckDB now raise `BackendCapabilityError`; Polars keeps its own engine error and Ibis SQLite keeps its declared refusal. `failure_behavior=ma.CaseFailureBehaviour.NULL` still returns NULL, and `CapabilityPolicy.trusted()` switches the check off.
- `conform` raises the same `BackendCapabilityError` on `narwhals-lazy` and `narwhals-pyarrow`, where it returned a silent NULL (the result-protection declaration now covers both dialects).

### Changed
- The message for several simultaneous null-emergence residues no longer says "conform"; relation verbs reach it too.

### Known limits recorded
- A bare `expr.compile(df)`, `Relation.compile()`, `explain()`, `columns` and `schema` do not carry or evaluate the check (no result frame).
- A row-dropping operation after the verb (`filter`, `remove`, `drop_nulls`, `sort` then `head`, an inner `join`) removes the bad row before the check runs and hides it (backlog 446, strict-xfail pinned). A projection that drops the check column (`with_columns(...).select("x")`) evaluates the intermediate before the projection.

## Unreleased — 2026-12-11 (Polars row frames, backlog 398 part 2)

### Added
- `.over(rows_between=(lower, upper))` now runs on Polars (eager and lazy), for `sum`, `mean`, `min`, `max`, `count`, `len`, `n_unique`, `std_dev`, `variance`, `product`, `mode`, `all`, `any`, `any_value`, `first_value`, `last_value` and `nth_value`, with every bound shape (preceding, current row, following, unbounded). It is a native `Expr.rolling` over each partition's row positions, so unsorted input, descending and multi-key ordering, no `order_by` (physical order) and no partition all follow the same row order as Ibis. Every aggregate in an expression is framed separately (`col("v") - col("v").mean()` is the deviation from the frame mean). An empty frame is NULL, as in SQL (the counting aggregates give 0); offsets larger than 2**40 rows mean unbounded.
- A frame whose lower bound is above its upper bound raises `ValueError` when the expression is built (Ibis raised `IbisInputError`).

### Changed
- The Polars refusal of `.over(rows_between=...)` that part 1 declared is narrowed to what Polars cannot lower: `corr`, `median` and `quantile`, and an aggregate or window function (`lag`, `lead`, ranks, `cum_*`, `diff`, fills, `first_value`/`nth_value`) nested inside the arguments of a frame-sensitive call (SQL rejects it too; the inner call would be evaluated inside each rolling window, silently, or panic). Both stay `BackendCapabilityError` from a declared policy. Narwhals still refuses every frame; its message now says "Use a Polars or Ibis backend".
- A framed window that mixes a ranking function with an aggregate is applied on Polars (Ibis still refuses it).

### Fixed
- Polars `nth_value` returns NULL beyond the partition or frame instead of raising `OutOfBoundsError`, and `nth_value(...).over("g")` no longer raises `ShapeError`.
- A window function nested inside a framed `first_value`/`last_value`/`nth_value` (`col("v").lag().first_value().over(..., rows_between=...)`) now meets the declared nested-call refusal on Polars instead of a `ValueError` ("requires .over()") from the missing-context check.

### Known divergences recorded
- Polars evaluates a frame with rolling windows: the cost grows with the frame length, so a frame with an unbounded side on a very large partition is slow (300,000 rows in 100 partitions: `(-1, 0)` 0.03 s, `(None, 0)` 1.6 s). Use `cum_*` for running totals.
- Ibis applies an outer `rows_between` to a `cum_*` sibling in the same expression (`cum_sum(v) + sum(v)` framed `(-1, 0)` counts the frame sum twice), unlike Polars; pre-existing, unchanged.
- Aggregates over a frame that holds rows but only nulls follow Polars' own rule on Polars (`sum` 0, `product` 1, `all` true, `n_unique` counts the null), exactly as the unframed aggregate does; Ibis gives NULL (and counts no null). `mode` over tied counts follows each engine's own tie rule.

## Unreleased — 2026-12-11 (window null ordering, backlog 398)

### Fixed
- Null sort keys now order the same way on Polars and Ibis in every window (`cum_sum`, `cum_max` and the other cumulative functions, `lag`, `lead`, `diff`, `first_value`, `last_value`, `nth_value`, and frames): they sort **after** the other values in ascending and descending order, as the window sort field's `nulls_last=True` default says. Polars sorted them first, so `col("v").cum_sum().over("g", order_by="o")` on `o=[2, null, 1, null, 3, null]` gave `[160, 20, 150, 60, 210, 120]` on Polars and `[40, 110, 30, 150, 90, 210]` on Ibis; both now give the Ibis result. An explicit `nulls_last=False` on a window sort field (built on the AST, `.over(order_by=...)` cannot set it) is honoured per key, in either direction, on Polars and Ibis. Rank functions are unchanged (they skip null keys).
- A window that holds a rank-family function (`percent_rank() + lag(v)` over several order keys) orders every call in it by the rank ordering on Polars and Ibis alike: rows whose keys are all null last, a partially-null row's null key first, in either direction. Polars applied nulls-last to the `lag`/`lead` beside the rank while Ibis used the rank ordering. Composites without a rank keep nulls last.

### Known divergences recorded
- Narwhals `.over(order_by=)` has no null-placement option, so Narwhals windows sort null keys where the underlying engine does (first on the Polars- and PyArrow-backed routes in the probes), unlike Polars and Ibis. Pinned with strict expectations in `test_window_null_order.py`.

## Unreleased — 2026-12-11 (Decimal round at high scale, #484 follow-up)

### Fixed
- `round(s, mode=...)` on a Decimal no longer fails or returns a wrong value near the type's limits. Ibis-DuckDB raised `ConversionException`/`OutOfRangeException` for `Decimal(37, 37)` at `s=-1` (the quantum did not fit the comparison type), for `Decimal(38, 37)` `5` at `s=-1` (doubling the remainder overflowed) and for a carry into the saturated source type (`Decimal(38, 38)` `0.5` at `s=0`, `Decimal(38, 37)` `9.5` and `Decimal(38, 38)` `0.95` truncated). Direct Polars overflowed on the same truncations and on the remainder doubling. Ibis-SQLite returned `5` for `5` and `1` for `0.5` (half-to-even) because parity came from the text `"5.0"`/`"1.0"`.
- Ibis-DuckDB and Polars decide ties from the integer part and an exact remainder, never from a value above `|x|`; the Ibis result of a negative-digit round is `Decimal(min(38, p + 1), 0)` so a carry into a new digit is kept. Ibis-SQLite rounds a decimal column (REAL there) with the float arithmetic and returns the same result types.

### Known divergences recorded (strict, in `test_decimal_round_sweep`)
- Polars keeps the operand's scale, so a rounded value needing more than `38 - scale` integer digits raises `ComputeError`/`InvalidOperationError` (Narwhals-Polars: same). Ibis-DuckDB raises when a negative-digit result exceeds 38 digits. Ibis-SQLite holds about 16 digits: past 2**52 units of the kept digit `to_zero` returns the value rounded to the result scale.
- pyarrow routes (pandas, Narwhals-pandas, Narwhals-PyArrow) keep the input precision: a carry that does not fit raises `ArrowInvalid` (or is wrong), `Decimal(p, p)` refuses `s=0`; Narwhals-PyArrow ties stay half away (NW-MATH-11); Narwhals routes refuse `half_away_from_zero`/`to_zero`.

## Unreleased — 2026-12-10 (conform conversions, backlog 432, 350)

### Breaking
- Conversions that lose fractional digits in `conform` (float to integer, Decimal scale reduction, including native integer declarations, nested children and dtype-only list/struct declarations) now follow a rounding policy instead of failing. The built-in default is `half_to_even`; `FieldDefinition.rounding` sets it per field and the new `TableSchema.rounding` (serialised as `x-mountainash.rounding`) sets a schema-wide default. Precedence: field, then schema, then built-in. Allowed values: `half_to_even`, `half_away_from_zero`, `to_zero`, and `"error"` (the strict form: `FractionalIntegerConversionError` for float to integer, `DecimalConversionRequiredError` for Decimal). **Breaking:** float to integer no longer truncates silently (Polars, pandas, SQLite) or half-even rounds only on DuckDB, it rounds half-to-even everywhere; Decimal scale reduction without a declared rounding no longer raises. Narwhals routes accept `half_to_even` and refuse `half_away_from_zero`/`to_zero` (narwhals#3698); Narwhals-on-PyArrow `half_to_even` ties follow NW-MATH-11. Under `"error"` a per-row check raises the typed error; it travels as a column, so a later row-dropping operation (for example a filter on the converted value) can remove a fractional row before the terminal check (a backlog item covers the redesign). Under a rounding mode no check is compiled. Bare `ma.col(...).cast("i64")` keeps engine semantics. `rounding` is valid on integer fields and round-trips through `x-mountainash.rounding`.
- Boolean to text in `conform` is `true`/`false` on every route (pandas was `True`/`False`, Ibis-SQLite `1`/`0`); null stays null.
- A value outside the declared true/false tokens (including an integer such as `2` declared Boolean) raises the new `InvalidBooleanValueError` instead of leaking the engine's sentinel error. Ibis-SQLite's throw-mode refusal is now a declared capability fact (`SQLite CAST leniency`); use `data_type: discard_value` there.
- Narwhals routes: float list/array elements and struct members declared integer are NOT checked for fractional values (Narwhals has no list-element expression, now a declared information fact); on Narwhals backends nested float to integer conversion keeps the container cast, which truncates fractional values, instead of applying the rounding policy.

### Fixed
- Ibis-DuckDB bytes to text decodes UTF-8 (it returned the escaped form `\xC3\xA9`); invalid UTF-8 raises, or is null under the null policy.
- Default-format text to datetime (`YYYY-MM-DDTHH:MM:SS[.f][Z|±HH:MM]`, offsets normalised to UTC) is native on Ibis-DuckDB and all four Narwhals routes (was a `BackendCapabilityError`); Ibis-SQLite remains a declared refusal. Narwhals has no null-on-failure parse, so the null policy stays refused there.
- Polars default datetime parse keeps nanoseconds on a declared nanosecond field (backlog 350); other fields keep microseconds.

### Known divergences recorded (pre-existing, strict-xfail pinned in the conversion matrix)
- Text to integer: surrounding whitespace is accepted on pandas, DuckDB and SQLite and rejected elsewhere; `"1.5"` becomes `2` on DuckDB and `1` on SQLite instead of failing. Text to date: SQLite rolls `2026-02-30` over to `2026-03-02`. Number to text spelling (`1` vs `1.0`, `1e-07` vs `1e-7`, SQLite `1.0e-07`) is incidental.
- Float to integer with `rounding="half_to_even"` on Narwhals-on-PyArrow rounds ties away from zero (NW-MATH-11); `half_away_from_zero`/`to_zero` are refused on Narwhals routes (narwhals#3698).

## Unreleased — 2026-12-11 (native structured values, backlog 249)

### Fixed
- Native `ARRAY`/`OBJECT` columns keep non-finite numbers, binary members and map values when another column holds JSON text. They were unexpectedly rejected with `ConformTransformError`, nulled or dropped under `discard_value`/`discard_row`, filled a second time, or reshaped. JSON text such as `"[NaN]"` and `"[Infinity]"` is still invalid.
- Validation no longer fails `type_format` for a native list or struct holding a non-finite number.
- A `jsonSchema` constraint over a value containing a non-finite number fails that row; it used to stop the check with an error.
- A GeoJSON value holding a `NaN` or an infinity anywhere (for example in a feature's `properties`) fails the `geojson` check with a `geojson.number` diagnostic at that location. Only non-finite coordinates were reported before. This affects GeoJSON held in a native struct; GeoJSON text was already rejected at `type_format`.
- A JSON-text `null_fill` (for example `"[1]"`) on a native list or struct column is decoded and applied. It used to raise a cast error, or return the fill text as a string column. An invalid fill fills nothing.
- Native columns conformed with `discard_value` or `discard_row` can be filtered, sorted and used as keys.
- Python lists and dicts in a pandas object column may hold infinities and `bytes`.

## Unreleased — 2026-12-10 (structured lineage, backlog 249 F4)

### Fixed
- Relations conformed separately to the same `ARRAY`/`OBJECT` declaration can be concatenated. `ma.concat([a.conform(spec), b.conform(spec)])` raised `UnsupportedStructuredTransportUse` because the two plans came from different conform nodes.
- A native list or struct column can be filtered, sorted, de-duplicated, exploded and used as a key after `conform`, as it can before. These raised `UnsupportedStructuredTransportUse`, which is meant for values that decoding can still change. Still rejected: JSON-text and opaque (pandas object) columns, and native columns conformed with an applied `discard_value` or `discard_row` action.
- Concatenating pandas relations that carry JSON-text structured fields no longer adds an `__index_level_0__` column to the result.

## Unreleased — 2026-12-10 (demand-driven local validation view, backlog 249 F1)

### Changed
- Validation reads source values into Python only when a check needs them: `ValueRule`s, `required` on a structured (transported) field, foreign keys, and keyed identity on a source with structured fields. Row, scalar and relation checks run in the backend and move only counts and failure rows. All consumers in a run share one read.
- Keyed identity on plain columns (`RowIdentity("keyed", ...)` with no structured fields) is checked with native aggregate queries using the backend's own key equality. Diagnostics and `IdentityInvalidError` are unchanged.
- If the shared read fails, only the checks that need local values report `"error"`; other checks run. When keyed identity needs the read, every check reports `"error"`, as a preparation failure does.
- `ValidationResult._materialized_source` is kept only for a failed datacontract `Validator` run, where `processor.pivot_all_fields()` and `interpolate_messages()` need it; other results no longer retain the source.

### Removed
- `DAGMaterializationSession.diagnostic_view()` and the `isolate_failures` constructor argument. Neither was used by any execution or validation path (backlog 249 F5).

## Unreleased — 2026-12-10 (schema declarations, backlog 410, 281, sweep 434)

### Fixed
- `ma.table_schema(columns, **metadata)` forwards every `TableSchema` keyword (`fields_match`, `missing_values`, `unique_keys`, `foreign_keys`, ...); `fields_match="open"` was silently dropped. Unknown keywords raise `TypeError`, as the constructor does
- `FieldDefinition.type` is normalised through `parse_universal`, so it is always a `UniversalType` after construction. String forms such as `"year"`, `"yearmonth"`, `"geopoint"`, `"array"` and `"list"` with `item_type` now conform exactly like the enum form (they raised `AttributeError` or `ConformTransformError`). `type=None` still means `any`
- A resource with a `schema` or a `dialect` is tabular: `DataPackage.to_relation_dag()` makes it a relation instead of an asset. The stored descriptor (`type`, `format`) is never rewritten

### Changed
- Unknown `FieldDefinition.type` names (`"nonsense"`, `"Integer"`) raise `UnknownDtypeError` at construction
- `to_relation_dag(overrides=...)` raises `OverrideTargetNotTabular` for an override naming a non-tabular resource (it was dropped silently) and `UnknownOverrideTarget` for a name no resource has (message lists the valid names); both raise before anything is built
- Drift reports now carry four cast-safety categories: `CastSafety.LOSSY` (`I64`/`U64` to `FP64`, `TIMESTAMP` to `DATE`, decimal pairs that only drop scale) and `CastSafety.NARROWING` (decimal pairs that lose integer digits). LOSSY is reported (`TypeDrift.safety == "lossy"`, `action == "coerce"`) and never enforced: the cast proceeds under every `data_type` policy and `freeze` does not raise. An integer column declared `number` now reports one `lossy` drift item (it reported none). NARROWING behaves as UNSAFE. The foreign-key check flags NARROWING and UNSAFE pairs, not LOSSY
- Behaviour change, decimals: a LOSSY decimal pair such as `Decimal(5,3)` to `Decimal(5,2)` under `data_type="evolve"` or `"freeze"` now casts by the effective rounding policy (default `half_to_even`; policy `"error"` raises `DecimalConversionRequiredError`) instead of keeping the source type or raising `SchemaDriftError`. It is reported as `lossy`
- Behaviour change, decimals: a lossless decimal widening (`Decimal(5,2)` to `Decimal(6,3)`, `Decimal(38,3)`) is no longer drift, is a plain cast with no rounding, and is accepted under rounding policy `"error"`

## Unreleased — 2026-12-10 (windows and ranks, backlog 398, 376)

### Fixed
- Ibis `.over(rows_between=...)` frames with preceding bounds: `(-1, 0)` and `(-2, -1)` raised `IbisInputError` and `(-1, 1)` returned a shifted frame. Preceding offsets are now signed as Ibis expects, so every frame shape matches SQL `ROWS BETWEEN` on DuckDB and SQLite (backlog 398 part 1).
- A row whose sort keys are all null gets a null rank for `row_number`, `rank`, `dense_rank`, `percent_rank`, `cume_dist` and `ntile` on every backend; with several sort keys a partially-null row is ranked with its null keys first. DuckDB and SQLite ranked null keys last, Polars `percent_rank`/`cume_dist` ranked nulls first and treated ties as distinct, `ntile` was 0-based on Ibis and used `floor(i*n/N)` sizes on Polars; it is now 1-based with SQL bucket sizes, over the ranked rows only. Narwhals multi-key ranks order null keys first (they ranked them last). `percent_rank` is `0.0` when one row is ranked (backlog 376).

### Changed
- `.over(rows_between=...)` is refused with `BackendCapabilityError` on Polars (it silently returned whole-partition results; row-frame lowering is backlog 398 part 2) and on every Narwhals dialect, through a declared GATE/BLOCK policy keyed on the new `__window__.framed` window-shape fact. Ibis (DuckDB, SQLite) refuses one framed `.over()` expression that mixes a rank function with an aggregate, because the rank function drops the frame.
- `percent_rank`, `cume_dist` and `ntile` on Narwhals raise `BackendCapabilityError` through a declared gate (was a backend-raised `NotImplementedError`).
## Unreleased — 2026-12-10 (round half-to-even, backlog 244, sweep 434)

### Breaking
- `round()` ties now go to even on every backend except Narwhals-on-PyArrow floats. Ibis-DuckDB and Ibis-SQLite rounded ties away from zero (`2.5 → 3`, `round(2)` of `0.125 → 0.13`); they now match Polars, pandas and Narwhals (`2.5 → 2`, `0.12`). Float `round(0)` on Ibis returns float64 (was int64) and no longer raises on `inf`/`1e307`. Callers relying on half-away use `round(n, mode="half_away_from_zero")`.

### Fixed
- `round(-1)` (negative `decimals`) no longer raises `OverflowError` on Polars and Narwhals-Polars, and rounds integers exactly over the whole int64 domain on Polars, Narwhals-Polars and Ibis. Decimal `round` on Ibis-DuckDB is exact (no float intermediate) and honours `mode`.

### Added
- `round(decimals, mode=)` with `"half_to_even"`, `"half_away_from_zero"`, `"to_zero"`. Narwhals routes accept `"half_to_even"` and refuse the other two through a declared capability policy (narwhals#3698).

### Known divergences (declared, strict-xfail pinned; NW-MATH-11)
- Narwhals-on-PyArrow rounds float and Decimal ties half away from zero (`round(0)` of `2.5` is `3.0`) and for negative `decimals`: Narwhals' PyArrow `Expr.round` has no mode (narwhals#3698) and no dtype-free Narwhals expression can correct it. It, and PyArrow-backed pandas, raise `ArrowInvalid` when `x * 10**decimals` overflows (`round(1e307, 2)`); both PyArrow routes cannot round int64 to 19 or more negative digits; numpy-backed pandas rounds large int64 through float.
- Narwhals-on-Polars `round(-k)` on an integer column keeps exact values but widens the dtype when `10**k` exceeds the integer range (Int8 `round(-3)` returns Int16): Narwhals cannot see the operand dtype. Polars and Ibis keep the dtype.
- PyArrow-backed pandas and Narwhals-on-PyArrow `Decimal` `round` keep the input precision: a carry into a new digit (`Decimal(2,1)` `9.5.round(0)`) overflows silently and negative digits beyond `precision - scale` raise `ArrowInvalid`; native pyarrow float `round` also returns values within one ulp of a representable result unchanged (`round(1.9000000000000001, 1)`).
- Floats of magnitude 2**52 or more with negative `decimals` can be one ulp inexact on Polars-engine routes (`round(5.4340135638844944e23, -1)`), pinned by `test_large_float_negative_decimals`.
## Unreleased — 2026-12-10 (relation verbs, backlog 405, 406)

### Fixed
- `Relation.unique("col", ...)` returns whole rows on every backend; Ibis returned only the key columns. `keep="none"` keeps only keys that occur once everywhere; `keep="any"` returns one whole row per key; an invalid `keep` raises `ValueError`; schema inference reports the full input schema for subset `unique` (backlog 406).
- `top_k`/`bottom_k` rank nulls after every non-null value on every backend, as Polars does; Polars/pandas/Narwhals ranked them first (backlog 405).

### Added
- `Relation.sort(..., nulls_last=False)` (`bool` or one bool per column; Narwhals-backed sources refuse mixed values with `BackendCapabilityError`).
- `Relation.unique(..., maintain_order=False, order_by=None)`. Keyed `keep="first"`/`"last"` and `maintain_order=True` follow input row order on Polars, pandas and Narwhals-eager, and raise `BackendCapabilityError` on Ibis and Narwhals-lazy unless `order_by=` is given; whole-row `unique(keep="first"/"last")` is ordinary DISTINCT everywhere (backlog 406).

### Breaking
- `sort` puts nulls FIRST by default in both directions on every backend, matching Polars. Polars-backed and Ibis relations previously put nulls last; pandas/Narwhals already put them first. Pass `nulls_last=True` for the old placement. Window `order_by` null placement is unchanged (backlog 405).
- `unique` on the Ibis Polars backend with columns or `keep` raises `BackendCapabilityError` (it lowers to a window function that backend lacks, IB-REL-01); it returned key columns only before.

## Unreleased — 2026-12-10 (captured-source reuse, backlog 435)

### Changed
- Validating an untouched `snapshot()` (with `validate_relation`, or as a `RelationDAG` resource) uses the snapshot as the prepared source instead of preparing it again: no second owned copy on Ibis, no second collect on Polars, and no source read unless a check needs local values. Relations derived from a snapshot, runs with a `plan=` or a different `backend=`, and other placements prepare as before.

## Unreleased — 2026-12-10 (ternary semantics, backlog 396, 423, 424)

### Breaking
- `ma.t_col(name, unknown={...})` sentinels are additive: a null is always UNKNOWN. A set that omitted `None` used to turn a null into FALSE (and, on pandas, `t_ne` into TRUE); it now gives UNKNOWN on every operation and backend. Callers who relied on null → FALSE must `fill_null` first. `{None}` and `set()` are accepted and equal the default (backlog 396).

### Fixed
- `Relation.filter(ternary_expr)` and `remove(...)` booleanize a non-terminal ternary predicate with `t_is_true` on every backend (Polars and Ibis raised, pandas raised `KeyError`, Narwhals-Polars silently kept UNKNOWN/FALSE rows); a terminal booleanizer such as `t_maybe_true()` is never re-wrapped. `select`, `with_columns` and aggregates keep raw -1/0/1 (backlog 423).
- A Boolean column or Python `True`/`False` used as an operand of `t_and`/`t_or`/`t_not`/`t_xor`/`t_xor_parity` is read as ternary (True=1, False=-1, null=0) on every backend. Bare columns are coerced at compile time from resolved column metadata, so ternary integer columns (-1/0/1) keep working; a float or text column raises the new `TernaryOperandTypeError`, and a column whose type cannot be read (pandas object dtype, a missing column) or a `ma.native(...)` operand raises `BackendCapabilityError`. `False` used to read as UNKNOWN on Polars and Narwhals and failed with untyped errors on pandas and Ibis (backlog 424).

### Added
- `TernaryOperandTypeError` in `mountainash.exceptions`.

## Unreleased — 2026-12-10 (GeoJSON residuals, backlog 404)

### Fixed
- A field declared `type=GEOJSON` with a JSON text source passes through conform unchanged on every backend, as ARRAY and OBJECT text does; the `<field>_type_format` and `<field>_geojson` checks decode it. Compiled contracts now validate on all nine backends (valid passes, invalid fails row-level, null passes) instead of reporting `error` outside Polars. Invalid text no longer throws in conform: it fails `type_format(geojson)`.
- Nested GEOJSON members and ARRAY elements decode JSON text before the GeoJSON checks (`/shape geojson.object` no longer fails valid text), and struct-typed members and elements are serialized to JSON text in conform, so valid values pass and null-coordinate rows fail row-level instead of erroring with a struct-to-string cast.
- A decoded object or array reaching a JSON-dtype leaf in structured transport (a GEOJSON member of OBJECT text, a GEOJSON element of ARRAY text) is carried as compact JSON text instead of failing with `BackendCapabilityError: Structured conversion to JSON is unsupported by direct Arrow casting`, so these payloads validate on all nine backends (backlog 404).

### Changed
- Struct-typed GEOJSON sources, and `parse_geojson`/`serialize_geojson` directly, are refused outside Polars through a declared GATE/BLOCK capability policy (`BackendCapabilityError` with the function key) instead of a raw `NotImplementedError`, on every Narwhals and Ibis dialect.

## Unreleased — 2026-12-09 (correctness sweep P0, backlog 434)

### Fixed
- `Relation.remove(predicate)` keeps rows whose predicate is NULL, as Polars `remove` does; it dropped them because it was lowered as `filter(~predicate)` (backlog 407).
- `ValueRule` rejects option keys its validator does not accept with a `CheckDeclarationError` naming the unknown key and the accepted keys, for every `ValueValidatorKey`; a misspelt key such as `alowed` was accepted and ignored (backlog 419).
- `to_typed_named_tuples` and `to_index_of_typed_named_tuples` annotate every column with the Python type its values have, from the canonical dtype mapping (`datetime.date`, `datetime.datetime`, `datetime.time`, `datetime.timedelta`, `decimal.Decimal`, `bytes`, `list[element]`, `dict` for structs and maps, `Any` where no scalar type exists). Date, timestamp and time columns were annotated `str` while the values were `date`/`datetime`/`time` objects (backlog 411).
- `to_dataclasses` and `to_pydantic` raise the new `MissingModelFieldsError` (a `ValueError`, importable from `mountainash.exceptions`, carrying `model`, `missing_fields` and `columns`) when a required field has no column, instead of filling it with `None`; a field with a default and no column keeps its default, and `apply_defaults=True` still replaces null values by defaults (backlog 411).
- `ma.relation([...])` over Pydantic models or named tuples reports its columns (and, for Pydantic, the declared scalar dtypes, like dataclasses) before collect; `.columns` and `.schema` were `[]`/`{}` while `to_dicts()` returned the fields. Pydantic names follow `model_dump`: declared fields not marked `exclude` (under `serialization_alias`/`alias` when `serialize_by_alias` is set), then held `extra="allow"` members, then computed fields, read from declarations without reading any row value. A model with a custom `model_serializer` or an `exclude_if` field has no declarable shape: its `.columns` is empty and `collect_schema()` raises `IncompleteSchemaError` (backlog 425).
- GeoJSON validation of text: the GEOJSON, GEOJSON_WINDING and TOPOJSON value rules and `TYPE_FORMAT` with `type="geojson"` decode JSON text with conform's strict structured loader, so a field declared `type=GEOJSON` no longer fails `<field>_type_format` and `<field>_geojson` on every non-null row. Valid GeoJSON passes, invalid GeoJSON fails with row-level failure cases, text that does not decode fails `TYPE_FORMAT` and is unknown to the other rules, and an already-decoded mapping is still accepted. Residuals are closed in the entries below (backlog 404).
- A `typing.Literal` annotation whose values share one exact type (`str`, `int` or `bool`; `bool` is not `int`) normalizes to that scalar type, so dataclass and Pydantic extraction type `Literal["public", "internal"]` as a string instead of `any` plus an "unrecognized type hint" warning. Literals of mixed types, `bytes`, `Enum` members or `None` raise `UnknownDtypeError` (extraction keeps its `any` fallback for them); `bytes` stays out because extraction lowers binary declarations to a string column that ingress refuses for bytes values, which also fails a plain `bytes` field. The allowed values are not retained as a constraint (backlog 339).

### Breaking
- The `preserve_dates` keyword of `to_typed_named_tuples` and `to_index_of_typed_named_tuples` is removed: annotations always name the value type, so `preserve_dates=False` (the default) existed only to mislabel date, timestamp and time columns as `str` (backlog 411).
## Unreleased — 2026-12-09 (execution observability, backlog 375)

### Added
- `ma.observe_executions()` reports the logical backend executions performed inside a block: forced source preparations, terminal result fetches (including `snapshot()`, scoped `capture()` and `fingerprint()`), cross-backend transfers and diagnostic views, on every backend. Ibis `collect()` and `to_ibis()` return the Ibis plan unexecuted and count nothing. One count may be several native statements; schema introspection is not counted. Each event is also logged at DEBUG on `mountainash.relations.execution`.
- `ValidationResult.execution_counts`: the counts for a `validate_relation` run, and per resource and for the foreign-key pass in `validate_dag`. A run of N row checks of which F fail is one source preparation plus N + F result fetches.

## Unreleased — 2026-12-07 (PyData Arrow boundary, backlog 121, 126, 127, 388)

### Breaking
- `PydataIngress.convert` (and the factory and every handler) returns an Arrow table for Python values instead of a Polars frame. Dictionaries of existing native Series, native frames and any result holding a column of Python objects Arrow cannot represent (UUID, `Path`, `Enum`, arbitrary objects, timezone-aware `time`) stay Polars frames; those columns are Polars `Object` columns holding the original instances and are Polars-only. `ma.relation(python_data)` keeps its Polars location and its API.
- Construction no longer samples: undeclared columns are typed from every value, so a late float turns an int column into `double`, sparse row keys and struct fields are never dropped, and an undeclared `Decimal` column is the smallest `decimal(p, s)` instead of `decimal(38, s)`.
- Construction only represents values. These succeeded before and now raise `PydataConstructionError` (a `ValueError`, importable from `mountainash.exceptions`, naming the column, the offending value's type and its first row): a column mixing text and numbers, Booleans and numbers, bytes and text, naive and aware datetimes, dates and datetimes, several time zones, `Decimal` and float, an int above 2^53 beside floats, an int at or above 2^63; a declared String holding numbers, Booleans, dates or bytes; a declared Integer holding fractional floats or text; a declared Boolean/Date/Datetime holding numbers or text. Convert with `conform` (or a Python custom converter) instead. `Decimal` NaN/Infinity and a 77-digit `Decimal` are errors too.
- Target conformance of Python data is the shared `Relation.conform` for every input shape. A field with `rename_from` now replaces its source (`raw` → `new` gives `new` plus the untouched columns, not `raw, new`), the target schema's `fields_match` applies (the former augmenting behaviour of list-of-dict, dict-of-list, dataclass and Pydantic input needs `fields_match="open"`), and row filters and failure policies are the shared ones. Python-only custom converters still see the original values once per target, and a column read only by such converters is no longer constructed.
- Declared columns are exact at every depth: a declared integer accepts integral floats (`[[2.0]]` into `list<int64>`), a declared timestamp/time/duration unit or float width that would drop precision raises, and empty inputs keep their declared typed zero-length columns (`()` and `[{}]` stay one row with no columns).
- Declared exactness also holds inside `map` and `dictionary` declarations (a fractional float into a declared integer map value or dictionary raises instead of truncating); a declared decimal, fixed-size binary, fixed-size list or nanosecond timestamp/duration that a value overflows names the offending value's type and row; an extended-precision NumPy float (`longdouble`) that a double cannot hold exactly, and a UTC offset that is not whole minutes, raise `PydataConstructionError`.
- The default ingress handler (scalar dictionaries, NumPy arrays, generators and iterators) builds Arrow like every other handler and reads a generator completely, so a late float no longer truncates earlier integers. Native frames stay Polars frames.
- Python egress reads map columns as dictionaries, rounds negative nanosecond timestamps down (as Polars rows do), and narrows nanosecond values inside maps and dictionaries. Importing a `decimal256` column nested in a map (or a union) into Polars is a `BackendConversionError`, not a panic.
- Model annotations of `datetime`/`time` no longer fix the Arrow type of a column that has values (they only type an all-null column), and `categories`-only or duration/year/geo declarations no longer constrain construction.
- Arrow export of a Polars `Object` column (`to_pyarrow`, `to_pandas`, `to_ibis`, a transfer to another backend, Narwhals over Polars, the logical snapshot) raises `BackendConversionError` instead of producing pointer bytes; importing a `decimal256` column into Polars or Narwhals over Polars raises `BackendConversionError` instead of panicking.
- Python outputs (`to_dict(s)`, `to_tuples`, `to_named_tuples`, `to_typed_named_tuples`, `to_index_of_*`, `to_dataclasses`, `to_pydantic`) read the result's own Arrow export; Polars-native results are read as Polars so `Object` columns return the original objects. Python values are unchanged (timestamps stay `datetime`, nanoseconds truncated to microseconds). `to_narwhals` keeps a pandas, Polars or Arrow result's native implementation; `to_dict_of_series_pandas` keeps the pandas index.
- Internal modules removed with no replacement: `EgressFromPolars`/`EgressPydataFromPolars` (now `mountainash.pydata.egress.egress_pydata.EgressPydata`), `DataFrameEgressFactory`, `BaseEgressDataFrame`, `EgressToPythonData`, `apply_hybrid_egress_conversion`, and the Polars-specific ingress helpers `apply_hybrid_conversion*`, `apply_native_conversions_to_dataframe`, `apply_custom_converters_to_dict(s)`.

### Added
- `PydataConstructionError`.

### Fixed
- `ma.sum_horizontal` now matches `pl.sum_horizontal` (backlog 397): nulls are skipped (a row of only nulls sums to `0`), it returns the full expression builder so `.alias()` works, and `ignore_nulls=False` restores null propagation. It is a dedicated `FKEY_MOUNTAINASH_SCALAR_ARITHMETIC.SUM_HORIZONTAL` node instead of a nested `+` fold. On Ibis, operand dtypes come from the input table's schema (both option values; Booleans are cast to integers); text and `ma.native(...)` operands, or compiling without an input table, raise `BackendCapabilityError`.

### Changed
- Known differences from Polars, as strict expected failures with capability facts: Boolean operands return `int64` (not `uint32`) and narrow-integer sums widen on Ibis (DuckDB one step, SQLite to `Int64`); SQLite returns `inf` for `-inf + inf` rows and has no UInt64/decimal/duration; Narwhals has no native `ignore_nulls`, fails on Arrow-backed Booleans (both option values) and (PyArrow) null literals, and treats pandas NaN as null.

### Known limits
- Conversions `conform` lacks on some backends (text to datetime on Ibis-DuckDB/SQLite and every Narwhals backend, text to Boolean on SQLite, UTF-8 bytes to text on DuckDB, float to int with a chosen rounding mode) raise the existing typed capability error. They are tracked as backlog 432.
- Pandas destinations keep their NumPy-backed import policy (NaN and null collapse, nullable large ints widen to float).

## Unreleased

### Changed
- PyPI publication is now triggered by pushing a tag `v<__version__>` on a commit on `main` (CalVer retired); manual dispatch and PRs are no-upload rehearsals, and the `publish` input is gone.

## Unreleased — 2026-11-28 (unused dependencies removed, Polars capped; backlog 399, 430)

### Breaking
- The `dbos` extra is removed (and no longer part of `all`); no mountainash code used it since the pipelines cutover. `pip install "mountainash[dbos]"` now warns about an unknown extra.
- The base install no longer pulls in `rfc3986`, `email-validator` or `elementpath`; mountainash never imported them. Code that relied on them arriving transitively must depend on them directly.
- Polars is capped at `<2.2`: Polars 2.2.0 requires strict struct casts to keep the same field names and order, which breaks by-name struct conform and casting (backlog 430).

## Unreleased — 2026-11-22 (W8 safe-location display for descriptor and resource errors, backlog 395)

### Breaking
- Errors now show only the known-safe parts of a location. `DescriptorError` attributes `reference`, `normalized_reference`, `rejected_value` (strings, path-likes, and strings inside lists/mappings), `descriptor_path` and `resource_name` hold the display form (`mountainash.core.safe_location.safe_location`): a URL keeps scheme, host, port and path and loses userinfo, query and fragment; any other string that starts with a scheme shows as `***`; local paths are unchanged. Other objects in `rejected_value` show as their type name; `bytes` show as decoded text. Previously these attributes held the original value with URL userinfo and query values masked.
- Native exception text and chains are gone from these errors. An `OSError` is chained as a fresh exception with only `errno` and `strerror` (no `filename`); mountainash's own descriptor and JSON Schema errors are chained as before; every other native exception (JSON decoder, Pydantic, HTTP library, transport not-found) is no longer `__cause__` or `__context__`. `redact_url_secrets` and the text-inspecting `raise_with_cause(error, cause, source)` are removed; `raise_with_cause(error, cause)` applies the type-based rule.
- JSON Schema declaration errors no longer include jsonschema's text: a `$ref`/`$dynamicRef`/`$recursiveRef` is shown in display form, and an invalid declaration reports only the jsonschema error class.
- `InvalidDescriptorSyntax.rejected_value` is `None`: malformed descriptor text (from `from_json`, `model_validate_json`, `from_path`) is no longer stored on the error.
- A scheme-less reference that begins with `//` (`//host/x.json`) is a network-path reference, not a local absolute path: without a base it raises `MissingDescriptorBase`, and as a base URI it is rejected as not absolute.

### Fixed
- Credentials in descriptor, JSON Schema, resource-read and `DataPackage.write` errors (review of 2026-11-03: partial masking of a password containing `@`, quadratic-time regexes on untrusted descriptor text, query tokens in `LocationNotAllowed`, JSON Schema `$ref` text, `OSError.filename` through `DataPackage.write`, path-like inputs).
- `ResourceRef.read_bytes`, descriptor resolution and `DataPackage.write` report filesystem `OSError`s with the display form of the location as given (pathlib collapses `https://` to `https:/`), not the path the operating system saw.

## Unreleased — 2026-10-29 (slim transport base install, transport backlog 33)

### Breaking
- `mountainash-transport`'s base install no longer includes its remote/profile stack (settings, auth-client, pydantic, universal_pathlib, httpx, fsspec). Local files work as before; reading URL resources (`https://…`) needs the new `http` extra (`pip install 'mountainash[files,http]'`). The cloud extras (`s3`, `gcs`, `azure`, `sftp`) include it.

### Added
- `http` extra forwarding to `mountainash-transport[http]`; `all` includes it.

### Fixed
- A missing transport extra now surfaces as transport's `MissingExtraError` naming the extra, instead of being relabelled "install mountainash[files]".

## Unreleased — 2026-10-28 (path and URL confinement by default, backlog 381)

### Breaking
- Descriptor loaders (`DataPackage.from_path`/`from_json`/`from_descriptor`, `datacontract`) confine locations by default. Relative resource paths resolve beside the descriptor (or against `base_uri` / the working directory), matching Frictionless. Absolute paths outside the root and remote resource paths and references need `policy=LocationPolicy(...)` (an `allowed_remote` allow-list, a different `root`, or `allow_unconfined=True` to opt out); `datacontract(source)` has no `policy` and confines to the source's parent directory. Packages and resources built in code stay unconfined.
- `mountainash-transport` is now a required dependency; the `storage` extra is removed. The `ibis` extra now includes `mountainash-files` (policy-confined Ibis reads that are not on the native allow-list use the files fallback).
- `StorageDescriptorResolver(allowed_schemes=...)` and `DescriptorReferenceSchemeDenied` are removed. Use `LocationPolicy(allowed_remote=...)`; violations raise `LocationNotAllowed`. The local and storage resolvers are merged into `DefaultDescriptorResolver`.
- Under a policy, an Ibis directory read is native only on DuckDB for paths without `[`, `*`, `?`; other Ibis directory reads raise `LocationNotAllowed` (use a glob). The existing Ibis `SCHEMA` directory limitation is unchanged.

### Added
- `DescriptorContext.policy` and `policy=` on `DataPackage.from_path`/`from_json`/`from_descriptor`. Policy and root survive `DataResource.model_copy` and `model_validate` of bound resources and packages.
- `ResourceRef.read_bytes`, schema and dialect references, native Polars/Narwhals/Ibis reads and the files fallback all obey the policy; native reads open the confined effective path literally (no glob expansion).

### Fixed
- A relative resource path in a loaded descriptor no longer resolves against the process working directory.

## Unreleased — 2026-10-28 (pipelines as macro-orchestration)

### Breaking
- Pipelines rewritten as macro-orchestration over the shared graph kernel: `Pipeline`, `Runner`, units (`PythonUnit`/`@unit`, `DagUnit`, `SourceUnit`/`CallableSource`, `SinkUnit` with `IbisTableSink` and `ParquetDirectorySink`, `PipelineUnit`), runner-owned `MemoryCheckpoint`/`FileCheckpoint`, and source coverage/cursor recovery. See `docs/guides/pipelines.md`.
- Removed: `PipelineBuilder`, `source()`, `@step`, `StepContext`, `StepDefinition`, `StepResult`, `StepMetadata`, `PipelineSpec`, `SimplePipelineRunner`, the DBOS runner, the pipeline resolver and workflow-id helpers, `PipelineStorage` and its memory/filesystem/dual implementations, the pipeline executor protocol and cache-key helpers, `PipelineStepRelNode`, `ParamsRelNode`, `fold_params`, `register_pipeline_bridge`, `register_params_optimisation`, `Relation.params()`, and `StepEmptyError` (including its `mountainash.exceptions` re-export).
- Kept with unchanged names and import paths: `ParamSpec`, `ParamAxis`, `expand_axes`, `EmptyPolicy`, `RetryConfig` (now also exported from `mountainash.pipelines`).
- `optimisation_registry` is unchanged; only the pipeline registration into it is gone.

### Added
- `RelationDAG.bind(**sources)` and the `mountainash.graph` container used by `Pipeline` and `RelationDAG`.
- Sink support matrix (DuckDB, SQLite, PostgreSQL × write mode × composite keys × self-dependent input). PostgreSQL cells need `MA_PG_URL`; they were run locally against `postgres:16`, no CI outcome observed.
- Closed-by-default sweep over unit kinds, checkpoint implementations, value kinds, write modes and run statuses (`tests/pipelines/test_closed_by_default.py`, `@pytest.mark.cell`).

## Unreleased — 2026-10-28 (location-centred transfer, backlog 248 C1 / 9 WI1+WI4)

### Breaking
- `backend=` on `collect`, `collect_with_drift` and `RelationDAG.collect`/`collect_with_drift`/`execute` is replaced by `target=`; `from_arrow(table, connection=...)` becomes `from_arrow(table, target=...)`. `RelationDAG.validate`/`validate_quick` keep `backend=`.

### Added
- `target=` accepts a family (`"polars"`, `"narwhals"`, `"ibis"`), a dialect identifier (`"narwhals-pandas"`, `"narwhals-lazy"`, `"ibis-duckdb"`, ...) or an Ibis connection; a collect can now land on a specific connection.
- `RKEY_MOUNTAINASH_REL.IMPORT_INTO` capability declarations: SQLite and lazy-only Narwhals import limits enrich `UnsupportedRelationTransportError.limitation`; MySQL/SingleStoreDB/Exasol owned-copy adoption is declared blocked.
- Ibis-Polars owned ingress imports Arrow in-process.

### Changed
- Transfers between locations use one per-family contract (`export` to Arrow, `import_into` a location) instead of pairwise routes; same-library moves (Polars wrapped by Narwhals, eager/lazy) skip Arrow.
- `to_ibis()` keeps the source connection; `to_pyarrow()` exports from the result's own family (no Polars hop) and builds conformed structured results from logical values. Native pandas output stays native.
- `to_pandas()` on a non-pandas result keeps Polars' date handling (`datetime64`, not Python objects).
- Arrow exported from Ibis names list children `item` (DuckDB used `l`), so equal logical types render identically across backends.

### Fixed
- Security gate: the `py.typed` marker now ships; dependency floors raised to patched versions (`pyarrow>=23.0.1`, `pydantic>=2.4`, `typing_extensions>=4.12.0`). The develop-side step-name/cache-key validation for pipeline filesystem storage (`InvalidStorageKeyError`) is superseded by this release's removal of that storage: `FileCheckpoint` never uses unit or scope names as path components (fixed-length sha256 stems; names stored inside the JSON), so names cannot traverse out of the checkpoint root.
- Resource reads bind to the resolved location (including under `dag.ref`) instead of reverting to Polars; schema-only inspection of a native Narwhals scan reads no rows.
- Arrow-backed (`pd.ArrowDtype`) pandas sources transferred to Ibis-SQLite no longer fail binding `pd.NA` (pandas schema metadata is dropped on export).
- Ibis-SQLite nested types and owned decimal copies (backlog 336) raise a typed refusal instead of a raw Ibis error.

### Known limitations
- Values imported into pandas (`target="pandas"`/`"narwhals-pandas"`, or a non-pandas operand computed alongside pandas) use Narwhals' NumPy-backed conversion so they mix with the caller's pandas frames: an integer column with nulls becomes float, NaN and null both become NaN, and decimals become Python objects.

## Unreleased — 2026-10-25

### Added
- Internal exact-scope executable-policy presence query, derived atomically with registry publication and preserved by reset/restore (backlog 372). Information-only records do not activate it.

### Changed
- Shared expression gate paths skip optional binding, capability lookup and metadata work when no executable GATE rule exists for the operation/backend/dialect (backlog 372). Publishing a rule reactivates the existing checks without rewiring. Native preparation, required metadata, child protections and other capability consumers remain unchanged.

### Fixed
- Extend the NW-WIN-05 multi-key window refusal qualification to Narwhals 2.27.1 with pandas 3.1.0, retaining pandas 3.0.6 (backlog 368). Only these verified version pairs are covered; single-key windows, other backends, ranking-dtype information and strict expected-failure exception filters remain unchanged. The upstream ordering defect is not repaired.
- `Relation.explode()` over several list columns on Ibis now zips elements positionally, matching Polars, instead of producing a per-row Cartesian product (backlog 377). On Ibis-DuckDB, rows whose lists cannot be zipped (unequal lengths, or null mixed with a list) raise like Polars' `ShapeError`; other Ibis dialects pad with nulls.
- `Relation.explode()` follows Polars' null/empty-list defaults on every list backend (backlog 378): a null list yields one null row (Ibis previously dropped it) and a row whose lists are all empty yields no row (Narwhals previously emitted a null row, since Narwhals pins `empty_as_null=True`). Non-List columns, such as pandas object dtype, keep native explode's error.

## Unreleased — 2026-10-24

### Changed
- Shared expression nodes reuse permitted native lowering within an equivalent input, window, element-binding and metadata context (371). Diagnostics and occurrence-specific lowerings retain ordinary traversal; evaluated results are not cached across operations or requests.
- Output-name inspection (`.columns`/`.width`) uses native column metadata and backend-owned row-index/cross-join layouts without compiling relations or decoding types when complete names are provable (370). Names do not certify execution: unsupported or invalid operations may still fail during ordinary schema compilation or execution. Unproven names retain existing fallback.
- Schema adapters implement `extract_names`; relation backend base mixins implement `infer_row_index_names` and `infer_cross_join_names`. Existing registries, native error policies and execution support are unchanged; extension-author guides describe the expanded contracts.

### Fixed
- Mixed-carrier cross joins targeting Ibis retain the native `x_right` output under an empty suffix in both names and structural schema evidence, with dtypes associated by original source names.
- DAG name inspection, schema resolution and drift assessment validate referenced roots before name traversal, including previously unvisited projection/set references. Missing references and cycles produce explicit DAG errors instead of recursive traversal failures; constraint edges remain excluded.

## Unreleased — 2026-10-22

### Fixed
- Unidentified native failures at materialization now propagate unchanged instead of being attributed to an unrelated successful conform field. Positively identified native issues and owned conform errors retain their existing enrichment.
- Numeric boundary safety is qualified in tests rather than enforced by new supplemental runtime guards. Scalar and container casts retain native conversion behavior; native overflow/wrapping limitations remain explicit. Removed the branch-added numeric predicates, numeric-only container reconstruction and unused safety metadata plumbing, restoring valid pandas general struct casts without a 342 waiver. Resolved-target widening and existing native failure scopes remain intact.
- Container conformance executes the selected recursive target without casting through superseded child widths (341). Child fills use that same target; untouched members retain target order, null parents remain null, and authored declarations remain unchanged.
- Coercing datacontract validation now consumes the same nested conversions and fills as logical conformance for JSON/opaque containers, including pandas-backed objects and lists. Non-coercing validation retains source values and structural aliases; no backend-specific validation path was added.
- Transported UInt64 members and child fills retain their selected unsigned type before Arrow inference, including containers with partially specified siblings. This removes an unintended signed-Int64 intermediate without adding range guards or changing explicit native cast semantics.
- Shared-schema conform: Ibis/DuckDB string values with a numeric null fill now convert through the deferred public relation path (`["4", None]` → `[4, 0]`, Int64). Failed conversions are not treated as original missing values.
- Conform output reconciliation honors explicit extra-column policies over presets and preserves row cardinality for literal-only projections.
- Nested shared definitions apply conversion and fill settings at every element level, including whole record/list fills; fixed-array element conversion preserves declared dimensions.
- Shared declaration fingerprints retain exact Decimal fill and constraint values without float conversion.
- Native schema extraction retains Arrow field qualifiers, pandas categorical representation and Polars fixed-array dimensions. Wrapped Arrow time precision remains available to conformance and schema checks without rewriting authored unknown parameters.
- Bare temporal-family metadata no longer invents precision/unit conflicts during schema comparison or `freeze` reconciliation; known different families still report a mismatch.
- Shared contract checks retain generated-class inheritance, nested field-local severity, concrete member/element diagnostics and within-collection element uniqueness without counting a duplicate row more than once.
- Typed Frictionless interchange preserves recursive declarations, extended requirements and temporal/Decimal values through JSON text. Referenced-schema errors retain their nested descriptor location without mutating raw resource storage.
- Native Decimal columns are not treated as lexical missing-value sources. Ibis finite Decimal literals retain their value's precision/scale before requested conversion, avoiding an intermediate SQL-default rounding step.
- Contextual geospatial resolution errors retain the containing field's name.
- Python ingress evaluates custom and native targets against unchanged source values across existing input shapes. Frame-based custom results remain aligned after row-discard policies, including empty results, without round-tripping untouched native columns through Python.
- Python egress projects custom targets before conversion without premature native casting, including renamed targets and native fan-out from the same source.
- Raw resource fields without type evidence remain UNKNOWN rather than becoming explicitly unconstrained declarations.
- Schema-level `missing_values=None` serializes as explicit `missingValues: []`, preserving disabled-sentinel behavior through JSON instead of restoring the empty-string default. Field-level inheritance is unchanged.
- `row_number()`, `rank()` and `dense_rank()` are 1-based on Ibis backends, matching Polars, Narwhals and Substrait (backlog 365). Previously Ibis-DuckDB/SQLite returned values one lower; IB-WIN-02 is resolved.
- `rank(method="dense")` and `rank(method="ordinal")` no longer pass a spurious `rank_method` option, so they resolve to `dense_rank()`/`row_number()` on every backend that supports those functions, not only Polars.
- `.over(order_by=[...])` replaces the ordering a ranking function takes from its receiver column, and every key (with its direction) is honoured by `row_number`/`rank`/`dense_rank` and order-dependent windows on Polars and Ibis (backlog 364).
- Narwhals ranks by every sort key on Polars-backed frames, and refuses window orders it cannot express — multi-key ranking on pandas/pyarrow/DuckDB, descending order-dependent windows on any Narwhals backend, multi-key order-dependent windows on pandas (NW-WIN-05, backlog 368) — with a declared `BackendCapabilityError` instead of silently wrong results (backlog 364).

### Changed
- Shared schema declarations use unnamed immutable `FieldDefinition` values and an owned ordered `TableSchema.fields` mapping. `.variant(...)` creates independent definitions; deferred operations capture declaration snapshots. The module remains `mountainash.typespec`; old model aliases are not retained.
- Direct `.struct.cast(...)` and `.list.cast_items(...)` require a complete `dtype`. Struct child expressions use `converted_fields`; declaration parsing and fill instructions belong to conformance. Retired `fields`/`element` execution options are removed rather than retained as alternate modes.
- Native type/schema construction is owned by registered adapters; physical relation description routes through the selected relation system, with Ibis dialect inspection isolated inside its backend.
- Persisted legacy nested declarations use the explicit pure `migrate_nested_field_declarations` boundary; ordinary typed reads validate the packaged recursive grammar and reject retired child-declaration keys.
- Declare Narwhals-pandas float64 ranking output (`row_number`/`rank`/`dense_rank`) as a native divergence (backlog 367); values are unchanged and no cast is applied.

### Qualification
- Resolved-container execution, JSON interchange and coercing/non-coercing contract consumers are locally qualified, with independent correctness, parsimony and principles reviews accepted. Item 373's final-approval gate remains removed; its debt remains. Explicit native numeric casts may overflow or wrap; exact boundary tests record limitations rather than add operational guards. Narwhals list limitations remain under 312/NW-LIST-05 and 319. Existing pandas typed-null literal broadcast (342), pandas nested masking (374), native empty-struct limits and untyped opaque-source Arrow inference remain separate limits. The coercing-consumer slice of 356 is repaired; broader debt is not silently closed.

## Unreleased — 2026-10-21

### Added
- Public `from_arrow(table, connection=None)` eagerly imports Arrow into a Polars Relation or a caller-supplied Ibis-DuckDB connection (item 9, focused ingestion slice). SQL import retains the exact connection without Polars ingress, uses existing owned-table cleanup, and requires an idle caller-owned connection. Populated and typed-empty logical schemas/values and subsequent Relation use are qualified; native datetime conversions remain unchanged.

## Unreleased — 2026-10-19

### Fixed
- Bare timestamp/duration expression casts and source-bearing conform preserve compatible source units and timezone rather than resetting to backend defaults (334). Native/computed casts bind from operand metadata on Polars, Ibis and Narwhals providers, including lazy DuckDB/Dask, without evaluating source rows to discover types. Temporal null fills retain fractional source values. Explicit targets and source-free defaults remain unchanged. Destination-imposed precision loss has exact passing conversion checks rather than a common reduced precision.
- Shared relation recipes reuse qualified lowering and transfers within one root compilation (352). Distinct recipes and physical destinations remain separate; later terminals observe fresh source data. Opaque native deferred plans retain occurrence-specific materialization where repeatability is not established.
- Compilation failures preserve the original error when owned-resource cleanup also fails; compiler and transport references are cleared on exceptional exit (352).

### Changed
- Account for the native Narwhals-pandas NumPy float/NaN-to-integer limitation (252) with a version-qualified descriptive catalogue note and strict cross-backend projection regressions for all integer widths. Casting behavior is unchanged: no source normalization or blanket refusal.
- Removed Ibis-Polars from pytest backend fixtures, execution matrices, and explicit backend cases (361). Direct Polars and Ibis SQL coverage remain; production runtime support is unchanged. The Ibis-Polars tail failure prompted this testing-policy change, not an upstream compiler repair.

## Unreleased — 2026-10-18

### Fixed
- Native Polars and Narwhals-over-Polars sampling now use deferred whole-row index selection rather than collecting during compilation (351).
- Ibis exact-count sampling uses deferred random ordering and a limit, preserving oversized Python count requests without overflowing SQL limits. Ibis tail keeps its count/offset inside the deferred query (351).
- Dask sampling defers one global sample through native partition execution and preserves pandas object-backed Decimal/list values (351).
- DuckDB, Spark/Connect and SQLFrame sampling now retain native deferred plans and Arrow terminals, including post-sample positional operations. Explain's fallback renders the prepared plan instead of evaluating a native object's representation (351).
- SQLFrame schema inspection no longer mistakes dynamic column attributes for callable schema methods (351).
- Data-contract sampling no longer invents a seed when omitted, preserving unseeded Ibis validation. Native sample snapshots keep checks and failure reporting on the same rows and release owned storage at the end of the run; the obsolete approximate-sample fallback is removed (351, PR 404).

### Changed
- Ibis exact-count sampling with a seed now has a concrete-dialect capability refusal for DuckDB, SQLite, PostgreSQL, MySQL, SingleStoreDB and Exasol. Fractional sampling and existing explicit policy bypasses are unchanged (351).
- Positive-offset Narwhals/Dask fetch is declared unsupported because native offset construction can evaluate source rows. Zero-offset/head and tail remain supported; explicit gate bypass is not a laziness guarantee (351, NW-REL-01).

### Qualification
- Narwhals-DuckDB literal wildcard/dotted/quoted projection failures (NW-REL-02) are deferred to item 355 by owner decision, not a delivery gate for 351. Physical export checks pass on Arrow 26 and 16; native Spark/Connect and SQLFrame-DuckDB smokes pass. Databricks qualification is SQL rendering only, not live execution; no full Narwhals-backend support or release qualification is claimed.

## Unreleased — 2026-10-17

### Added
- Parameterized literal/cast and `FieldSpec.dtype` construction (340) through the existing shared dtype registry: timestamp, time, duration, recursive list/struct, fixed-array and Decimal declarations. Partial targets retain compatible source parameters; whole UNKNOWN targets request ordinary inference/no conversion. Recursive descriptor persistence retains authored UNKNOWN/None distinctions and legacy child metadata under canonical dtype precedence.

### Qualification
- Item 340 remains in progress, not release-qualified. Native failures and representation boundaries remain tracked under 131, 298, 314, 342–344 and 346–350. Generic scalar-only projections preserve input-row cardinality without changing aggregate behavior. DuckDB aware-nanosecond loss is explicitly accepted for now and tracked in 345; native execution remains available without a new refusal.
- Unsupported structured conversions retain explicit capability boundaries rather than per-cell backend emulation. Logical transport uses direct Arrow casts and existing Python temporal parsing; native structured conform uses the selected backend. Opaque native logical refinements and conversion metadata requiring a separate backend execution are unsupported.
- Corrected Ruff import/style violations in the parameterized dtype implementation while preserving runtime protocol annotation resolution.

## Unreleased — 2026-10-16

### Added
- Canonical `FieldSpec.dtype` declarations and tagged Frictionless descriptor round trips (333), including dtype-only declarations, native override precedence with mismatch/unverified warnings, and shared conform/inference/schema lowering. Native objects retain parameters in owned in-memory snapshots and are recursively rejected at the descriptor boundary. Integration with native-first schema inspection retains detailed dtype projection and executable native evidence, including nested fields. Existing temporal default-unit loss (334) and NumPy-backed pandas nullable integer casting (252) remain unresolved.

### Fixed
- Resource schema inspection (311) uses mountainash-files discovery before execution fallback for remote paths, archives, globs and non-native formats/dialects. Source schema evidence feeds the existing backend compiler and conform path; complete discovery avoids result collection even with execution permission. Bounded observations remain best effort, and missing-source/access/parse errors are not execution retries.
- Polars 2 migration (332): replace removed String-to-temporal casts with native planning-time parsing on Polars and Narwhals-on-Polars, including nested List/Array/Struct values. Preserve target units, naive wall-clock versus zoned instant semantics, parent nulls, failure policies and window composition. Declared Date ingress and date-range validation now complete through the repaired cast path. The dependency requires `polars>=2,<3`.
- Polars 2 list-to-struct conversion (332): lower declared upper bounds to explicit field names, preserve explicit-field precedence (including zero fields), ragged padding and the existing null-list-to-null-fields result.
- Polars 2 relation fingerprints (332): use the current seeded hash API while retaining two-lane accumulation, row-order/batch invariance and persisted profile identity. Hash compatibility remains qualified by the recorded Polars version; fingerprints from different Polars versions are not interchangeable.
- Reconcile native Decimal qualification on Polars 2 (332): floor division, modulus and reverse forms now execute on the five Polars-kernel provider identities; power remains unsupported. Regression coverage retains exact values, native zero-divisor errors, signed rounding carry, sufficient integer capacity and resolved-schema consistency instead of pinning incidental output precision. No arithmetic emulation or authored-cast policy change is introduced.
- PostgreSQL dynamic case-insensitive `str.regex_contains()` patterns, including native Ibis expressions, now receive a declared `BackendCapabilityError` on Ibis 12.0.0 / SQLGlot 29.0.1 / PostgreSQL 16.15 (321, IB-STR-16). Native literals and sensitive plain-column matching remain allowed. Trusted, excluded-semantic and unqualified executions retain native lowering; unknown forms are not classified as supported. No SQL rewrite is added, and case-sensitive concatenated patterns remain unresolved.
- PostgreSQL Decimal conversion with `failure_behavior="null"` now raises a declared `BackendCapabilityError` under selected semantics protection on Ibis 12.0.0 / SQLGlot 29.0.1 / PostgreSQL 16.15 (322, IB-CAST-04). This deliberately refuses the mode even for valid/null inputs because native `TryCast` lowers to strict `CAST`. Explicit `failure_behavior="throw"` remains available; conform discard conversions share the gate. Trusted, excluded-semantic and unqualified executions retain native behavior. No SQL workaround is added.

## Unreleased — 2026-10-15

### Fixed
- Retired the HTTP schema-completion expected failure (311) after qualification with mountainash-transport PR #103. Opt-in completion now exercises the real HTTP reader successfully; this does not add a remote metadata-only reader.
- Narwhals-pandas dynamic `str.regex_contains()` patterns now receive a declared `BackendCapabilityError` under selected protection on Narwhals 2.27.1/pandas 3.0.6 (313). Python-string and expression-literal patterns remain supported; working dynamic patterns on other providers are unchanged. Other dependency versions remain unqualified rather than automatically blocked.
- Ibis 12.0.0 now receives declared, dialect-scoped capability refusals for public Decimal conversion on MySQL, SingleStoreDB and Exasol (missing `RegexReplace`, 323), and regex matching on Exasol (missing `RegexSearch`, 330). Other operations, versions and existing policy presets are unchanged. These gates do not repair translators or deny the databases' native Decimal/regex facilities.
- Narwhals-PyArrow dynamic regex patterns now receive a literal-only capability refusal on Narwhals 2.27.1/PyArrow 26.0.0; string and expression-literal patterns remain allowed. Public Decimal conversion now receives typed adapter-unavailability refusals for Narwhals 2.27.1 with PyArrow 26.0.0 or DuckDB 1.5.6. DuckDB dynamic regex and ordinary conversions are unchanged; other versions remain unqualified. No native-provider implementation or workaround is added (313).

## Unreleased — 2026-10-14

### Added
- Detailed native schema values in `mountainash.core.dtypes` (311): timestamp precision and awareness, time precision, duration semantics, recursive lists/structs, fixed-array dimensions, and retained native refinements. Native Null and dynamic/object types remain explicit instead of becoming unknown or string. Existing TypeSpec/Frictionless exports continue to use broad type families; these metadata descriptors do not introduce new cast targets.
- Native-first relation schema resolution (311): `.schema` uses available backend inference for computed outputs, and `.collect_schema(*, allow_execution=False)` requires complete names and detailed dtypes. Execution is opt-in and metadata remains the first choice even with permission. Standalone and DAG-bound relations share resolution; native inference errors retain their original types.
- Opt-in schema completion (311) evaluates unresolved ordinary plans without bypassing conform/residue checks and releases owned SQL resources on success and failure. Bound SQL inspection retains physical temporal, interval, fixed-array and wide/unbounded numeric details; eager value-dependent promotions remain unresolved until execution is permitted.

### Changed
- Raised the Narwhals minimum to 2.27.1 so pandas-backed string casts preserve nulls instead of converting them to text (#391); no local workaround or runtime gate is added.
- Removed the transit policy registry, call wrappers, tracing API, AST census and inventory generator (248, first deletion slice). Native operations, conversion routes, outputs, placement, ownership and real conversion errors are unchanged; the wrapper's pandas-result rejection and trace records are retired. Upstream-internal pandas, native pandas execution and requested pandas output remain supported. Conversion simplification and validation/materialization work in 248/249 remain open.
- Simplified Polars output and operand conversion by delegating recognized pandas, Arrow and Ibis imports to the native Polars constructor. Native Polars passthrough, Narwhals conversion, lazy execution and existing conversion errors remain unchanged; pandas inputs and requested pandas outputs remain supported.
- Raised the pandas minimum to 3.0.0 so typed-null String columns retain their string type on Arrow export (#392). Pandas 2.x is no longer supported; the Arrow minimum is unchanged. Native interval-construction tests retain version-aware applicability for #386, separate from expression compilation.

### Fixed
- Schema inspection (311) preserves independently known column names when dtype compilation requires unsupported transport. DAG-bound data-dependent outputs no longer advertise stale input columns, and package export refuses to discard declared foreign keys when output fields are unavailable.
- Install the existing pinned `pytest-mock` test dependency in the CI Hatch environment so migrated ownership, extraction and reuse tests can resolve their `mocker` fixture.
- Remove the logical-snapshot test's blanket `to_pandas()` prohibition; retain owned-copy/extraction counts and assert exact snapshot values across Ibis backends.
- Materialization residue checks now inspect Arrow scalar values rather than scalar-object truthiness, preventing false/null markers from rejecting valid results on PyArrow 16 while retaining true-marker rejection.
- Removed the obsolete egress-factory test requiring pandas input rejection: pandas is registered, and the test depended on incidental version-specific type detection rather than a supported rejection contract.

## Unreleased — 2026-10-13

### Added
- Cross-backend declared-Decimal arithmetic coverage (288): direct native arithmetic is separated from explicitly authored Float64 computation and final Decimal conversion, including operand forms, reductions, rounding modes, nonfinite values and capacity boundaries. Existing Decimal cast/product refusals and native extraction defects remain visible; no automatic widening or numerical policy is introduced.

### Fixed
- `dt.to_timezone()` now uses native Ibis timestamp casts instead of refusing every Ibis call (310), retaining the declared timestamp scale. DuckDB and Polars return the requested timezone; SQLite supports UTC and already-matching no-op casts. Dialect-specific precision and composed-expression behavior remain native, documented divergences rather than conversion gates.
- Removed a redundant tier marker from the direct-Decimal aggregate tests so CI's single-tier collection guard passes; inherited cross-backend coverage is unchanged.
- Composed window expressions now inherit their enclosing `.over()` context, allowing `pct_change(...).over(...)` to compile its nested lag without applying a second native window. Existing backend window limitations remain.
- `factorial()` now reports its existing unsupported status explicitly instead of returning `None` from an unfinished builder.
- Generated datacontract checks now accept valid native Polars arrays, including empty arrays and optional nulls (backlog 290). The logical snapshot boundary unwraps array cells before validation without a JSON round-trip; required and nested constraints remain enforced.
- Flat dataclass source declarations now survive relation schema inference, allowing conformance and structured joins without caller-side materialization (backlog 289). Single instances and homogeneous lists use metadata only, with no row scan; mixed-class schema completeness is not guaranteed.
- ASOF schema inference and transport lineage now omit merged right-side `on`/`by` keys, so `select(*joined.columns)` and subsequent joins no longer reference phantom columns (backlog 255). Pandas-backed nearest ASOF preserves left-column order; matching, tie selection and row ordering are unchanged.
- Projection schema inference now preserves source types through field aliases and name-only selectors, and reports `UNKNOWN` for computed outputs instead of retaining a replaced column's stale type (backlog 303, #376). Decimal conform introspection accepts unknown evidence without weakening concrete conversion or terminal validation.
- Ibis-DuckDB fingerprint batches now safely conform to the compiled result's declared Arrow schema, fixing Decimal arithmetic schema mismatches (backlog 304). Typed-empty results and reader/transaction ownership are preserved. Overflow and fractional-digit loss raise; authors remain responsible for explicit Decimal widening.
- Flat dataclass and Pydantic ingress now uses declared scalar source types during construction, preserving late non-null values and typed all-null columns (backlog 302). Nullable Pydantic annotations resolve to their value type without changing whether the field is required.
- PyData ingress accepts keyword-only `source_spec` and `inline_conform`. Explicit source declarations override model annotations; unrefined `ANY` falls through to existing evidence. Target `type_spec` remains separate, target conversion defaults to enabled, and undeclared row inference remains bounded to 100 rows with no extra scan or retry.
- Conversion-boundary CI checks now enforce policy against the live AST census rather than a copied source-fingerprint snapshot. Unwrapped/unknown boundaries and prohibited transit remain rejected; the inventory CLI remains available for audit reports.

## Unreleased — 2026-10-12

### Fixed
- `ma.concat()` now widens top-level timestamp precision before native unions on Polars, Narwhals and Ibis-DuckDB/Ibis-Polars, fixing UTC column/literal schema mismatches without fractional loss (#369). Optional `timezone="..."` normalizes all-aware columns to an explicit IANA target before union/distinct; naive and mixed-awareness columns are not localized. SQLite retains native default concat and reports `BackendCapabilityError` for explicit aware normalization; lossless SQLite reconciliation remains unsupported.
- `str.regex_contains()` now accepts literal expressions and per-row/computed patterns through the public expression API (#364), preserving conditional projection names without native wrappers. Dynamic patterns execute on Polars, Narwhals-Polars, Ibis-DuckDB and Ibis-SQLite; Narwhals-pandas/PyArrow and Ibis-Polars retain native restrictions. Literal patterns and `regex_match` remain supported. Opaque native-expression metadata is unchanged; the ignored `case_sensitive=False` option remains separately tracked in backlog 297.
- `str.regex_contains()` and its literal-only `str.regex_match()` wrapper now honor `case_sensitive=False` using native regex flags (backlog 297). Explicit inline flags retain their native meaning; default behavior, dynamic-pattern restrictions, Unicode rules and null handling remain backend-native.
- `str.regex_contains()` now accepts literal expressions and per-row/computed patterns through the public expression API (#364), preserving conditional projection names without native wrappers. Dynamic patterns execute on Polars, Narwhals-Polars, Ibis-DuckDB and Ibis-SQLite; Narwhals-pandas/PyArrow and Ibis-Polars retain native restrictions. Literal patterns and `regex_match` remain supported. Opaque native-expression metadata is unchanged.
- `Relation.with_row_index()` now exposes its native ordinal dtype and column placement during schema introspection, including DAG references (#366). Unresolved references expose the ordinal with `UNKNOWN` dtype without requiring execution; native execution and collision behavior are unchanged.
- Row-index documentation and cross-backend assertions now distinguish native frame positions from SQL's unspecified row order and row-to-ordinal assignment. Ordinals are not persistent identity, and unresolved metadata does not certify complete source fields or native column order.
- Whole-row `Relation.unique()` now preserves inferred input field names, order and types, including empty inputs and downstream joins (#365). Keyed DISTINCT and execution behavior are unchanged.

## Unreleased — 2026-10-11

### Added
- Top-level decimal conversion through `Relation.conform()` with explicit `FieldSpec.rounding`, persisted as `x-mountainash.rounding` beside dtype (280). Reuses the native decimal cast and existing coerce/discard policies, preserves exact output/inferred types, and applies existing numeric-text preparation and null filling on conversion. Matching decimals remain unchanged, including nulls; evolve/freeze and missing-column policies are unchanged. Existing precision, backend and rounding limits still apply.

### Changed
- The Ibis extra now requires Ibis 12+ and SQLGlot `>=29.0.1,<30.18.0`, matching mountainash-data. SQLGlot 30.22.0 still fails Ibis 12 table deletion; the existing ceiling remains necessary.
- Local/CI analytical rehearsal pins are Ibis 12.0.0, SQLGlot 30.17.0 and DuckDB 1.5.6. DuckDB test environments no longer impose `<1.3`; their floor is 1.5.6.
- Backward ASOF on Ibis-DuckDB permits any right row tied at the nearest eligible key; last-input-row selection is not portable. The duplicate-right regression accepts either valid complete output on DuckDB and retains exact last-row assertions on other backends. No runtime planner override or xfail is used.

### Fixed
- The `ibis` extra declares `mountainash-data>=0.1.0` in source, required by the existing SQL transaction/owned-copy integration (261). Its floor-only bound takes effect with the next release. Base installations remain Data-free; development/CI source constraints and release import checks include the dependency. Public-extra installation still requires sibling publication.
- Ibis semi/anti joins between identical or structurally equal relations no longer raise `IbisInputError` (258).
- Narwhals semi/anti joins using `left_on`/`right_on` preserve the left-only output without projecting absent or duplicate right columns (258).
- Ibis dialects and all Narwhals variants (including pandas DataFrames routed through Narwhals) now reject product aggregates with `BackendCapabilityError`; Polars product behavior is unchanged. Retired the Ibis `EXP(SUM(LN(x)))` workaround recommendation and historical product-divergence examples (239).
- Cross-backend tests import exceptions from DuckDB's public API rather than the removed `duckdb.duckdb` module, allowing collection on current DuckDB releases.
- The compound eligibility regression explicitly sorts its output instead of expecting an incidental DuckDB filter-order failure; eligible-row assertions remain unchanged.

## Unreleased — 2026-10-10

### Added
- `ma.DecimalDtype(precision, scale)`, an exact decimal descriptor, with `.cast(DecimalDtype(...), rounding=...)` for native conversion on Polars, Polars-lazy, Ibis-DuckDB and Ibis-Polars, and `ma.lit(value, dtype=...)` for typed literals. `rounding=` takes `"half_to_even"`, `"half_away_from_zero"` or `"to_zero"` and is required for decimal targets. The value is rounded once, from the text as written, by the engine's own text-to-decimal cast, so the result does not depend on the target precision (`"1.2451"` gives `1.25` at both `(10,2)` and `(16,2)`). Exponent text is passed to the engine, not interpreted by mountainash. Integer-part overflow always raises; invalid text raises or becomes null per `failure_behavior`. The Narwhals-based backends and SQLite refuse with a declared `BackendCapabilityError` (Narwhals #3698/#3702). Cast targets are limited to precision 16 (declarations allow up to 38) because Polars' own `Decimal.round` aborts the process when a carry exceeds the type's width. Known limits, all documented and each covered by a strict test: `to_zero` on the Ibis backends is exact only within `17 - p` digits past the scale (a value that already fits the target is never changed); DuckDB mis-rounds exponent text below the last place and cannot parse some exponent text at scale 12 or more under the two half modes; and an exact tie written with an exponent follows the engine's own tie rule. Text is classified as a number by its shape, so a finite number too large for any float raises under both failure behaviours. See [Exact decimals](docs/website/features-technical/typespec-conform.md#exact-decimals) (241).
- `FieldSpec.dtype` declares a field's exact decimal. It persists under `x-mountainash.dtype` (including inside object and array-item fields), lowers to each backend's native decimal, is extracted from native decimal columns with precision and scale kept, and is compared by `compare_specs`. A malformed `x-mountainash.dtype` raises `InvalidDtypeDeclaration` on load.
- `conform()` verifies a declared decimal field and never converts it: a matching column passes unchanged (previously a decimal column raised during conform), and any other type follows the `data_type` policy, with `coerce`/`discard_*` raising `DecimalConversionRequiredError`. A missing declared decimal column under `null_fill` becomes a typed decimal null (241).

### Changed
- Native decimal columns now extract as `NUMBER` fields carrying `dtype` instead of raising `UnknownDtypeError`, and relation schema inference reports them as `DecimalDtype`. `.cast` is now provided by a Mountainash extension builder that builds the unchanged Substrait cast for every non-decimal target.

## Unreleased — 2026-10-09

### Added
- `Relation.fingerprint(keys=..., columns=..., batch_size=5000)` for scoped, runtime-versioned per-column drift fingerprints on Polars and Ibis-DuckDB. Includes exact row counts and typed compatibility descriptors; PostgreSQL is deferred pending reader lifecycle fixes. See [Selective fingerprints](docs/guides/selective-fingerprints.md).

## Unreleased — 2026-10-08

### Added
- Owned `Relation.snapshot()` and `ma.materialization_scope()` with checkpoint policy, detach, and sequential batch capture (257). See [Owned snapshots](docs/guides/owned-snapshots.md) for supported routes, lifetime, and SQL preparation limits.

### Fixed
- Repeated Ibis DAG, validation, logical-terminal, and transport materialization now observes fresh source values while earlier results remain alive (257).
- Ibis `collect()` documentation now describes deferred pass-through behavior.

## Unreleased — 2026-10-01

### Changed
- `Relation.conform()` and `Validator` now own the declarations they acquire. Editing a TypeSpec, contract override, contract `Config` or contract class after building a conform relation or `Validator` no longer changes that consumer; construct a new one to use the edit. Compiled validation checks isolate expression argument, option, conditional and window containers while native values and callbacks stay uncopied. Errors from a contract's `to_typespec()`/`to_checks()` now surface when the `Validator` is constructed.
- Grouped and global aggregates now enforce backend-independent scalar names for keys and measures, including direct AST and DAG plans. Nested aliases and name transformations are retained; literal-first reductions use `literal`. Ibis-generated names are replaced; use explicit aliases to retain a chosen historical name.
- Aggregate keys and measures share one collision namespace. Repeated reducers of one column and key/measure collisions require distinct aliases. Complete aggregate schemas raise when native/selector output names or cardinality are unavailable, without gating otherwise supported metadata-free collection.
- Aggregate key types follow ordinary source fields through name-only wrappers rather than matching the output name to an unrelated source column. Computed keys and measures remain `UNKNOWN`.
- DAG descriptor export omits unavailable optional schema by default, but raises `MissingResourceSchema` if doing so would discard declared foreign keys. Strict export rejects incomplete schemas; malformed-plan and duplicate-name errors still propagate.
- Relation `select` and `with_columns` now assign backend-independent names to resolvable single-output Mountainash expressions. On Ibis, `.with_columns(ma.col("n").fill_null(0))` replaces `n` instead of adding a generated `Coalesce(...)` column; use `.alias("filled_n")` to add a column while retaining `n`.
- Membership projections inherit the needle's name: `.with_columns(ma.col("n").is_in([2, 4]))` now replaces `n` rather than adding the historical `literal` output. Use `.alias("is_member")` for a separate result.
- Duplicate resolved projection outputs raise a build-time `ValueError`, including on Narwhals-pandas, which previously retained the last expression. Incomplete projection schemas now raise explicitly, and metadata lineage fails when output names cannot be mapped safely. Native aliases do not prove single-output cardinality.
- See [Projection and aggregate output names](docs/guides/projection-naming.md) for requires-alias operations and compatibility boundaries. Standalone compilation, selector support, DISTINCT routing and literal-only select row counts are unchanged; no backend parity is claimed for empty-name materialization.
- Keyed joins now produce one output contract on every backend: all left columns, then all right columns, and `.columns`, collected data and structured-field lineage agree. `left_on`/`right_on` joins keep the right key (Polars and Narwhals previously dropped it for some join types); pass `coalesce=True` to merge the keys into the left key column (for right/outer joins its value is `coalesce(left, right)`). `on=` joins still merge by default; `coalesce=False` keeps `<key>_right`.
- Narwhals right joins now suffix right-side name clashes (previously the left side); Polars right `on=` joins use the left-then-right column order.
- A right column whose suffixed name is already taken becomes `<name><suffix>_1` (then `_2`, …) with a `UserWarning` at execution, instead of a backend error. Nested joins on the same fields therefore yield `w_right`, `w_right_1`, ….
- `.columns` names raw Python data passed to `join()` (a dict of columns or a list of row dicts); dtypes are reported as unknown until execution.
- With `coalesce=True`, a merged key whose two sides have different dtypes reports an unknown dtype in `.schema`, matching projection inference for `coalesce`.

### Fixed
- Value checks, including `TYPE_FORMAT`, now construct Boolean failure masks for empty input instead of reporting a `Null`-typed filter-predicate error. Existing conformance/backend limitations and nonempty/null behavior are unchanged.
- Row-dict data converted to Arrow (raw join/union operands on Ibis, transport preflight, JSON record resources) keeps keys that first appear after the first row; previously Arrow's first-row inference silently dropped them.

## Unreleased — 2026-09-29

### Changed
- Capability information and policy declarations now require explicit applicability; declaration-derived `since` is removed. Explicit unbounded scope remains valid.
- Capability version constraints use standard PEP 440 specifiers and public packaging range APIs (`packaging>=26.3`), replacing raw endpoint and numeric-release matching. Prerelease, local-version and policy-overlap semantics follow packaging.
- Existing capability JSON and Markdown reports include authored applicability. Missing runtime observations remain permissive; test-owned checks reject missing required observations in controlled verification.

## Unreleased — 2026-09-22

### Added
- Version-aware capability applicability: authored finite unions of environment regions with PEP 440 package/interpreter ordering, numeric-release engine ordering, and opaque exact equality; matching is three-valued (applicable / not applicable / indeterminate), and explicitly unconstrained declarations match without acquiring version coordinates.
- Optional stable `variant` qualifier on capability declaration keys with full-identity exact lookup; same-key variants coexist without overwrite, unqualified lookup never falls back to a variant, and declaration history preserves narrowing, splits and merges as immutable captures.
- Shared `CapabilityIssueClass` taxonomy on descriptive information and executable policy rules; information labels are never copied into executable classification.
- Execution policies `CapabilityPolicy.checked()`, `native_debugging()`, and `trusted()` with the request-local `capability_policy()` scope. Runtime consumers — gates, immediate and materialization error enrichment, and result protection — are selected via policy demand; the frozen execution context threads compile → visitor → backend systems, DAG execution freezes the policy at public collect/execute, and validation freezes it at validate entry.
- Opt-in coverage diagnostics exposing applicability and policy selection per record: render CLI `--environment`/`--policy` views with `--output`, and `build_coverage_report(environment=..., policy=...)`. Default coverage artifacts remain unchanged.

### Changed
- Optional protection and enrichment actions run only when the active policy demands them. Trusted execution does not disable required backend conversion, ordinary argument validation, or explicitly requested conformance; unknown version coordinates neither manufacture a policy outcome nor certify support, and native construction observations are never attributed to later Mountainash execution.

## Unreleased — 2026-09-19

### Changed
- Separate descriptive capability information from explicit concrete-dialect protection policies; family descriptions compose with their original identity and provenance, without executable inheritance.
- Move required argument preparation, validation and intrinsic backend refusals into backend implementations, independent of catalogue descriptions and optional protections.
- Publish information and policy atomically; reject ambiguous competing policies instead of resolving them through specificity or registration order.
- Extract capability-owned scenarios and observer bindings into ordinary tests, remove their production schemas and the unused routing-metadata accessor, and migrate coverage/divergence/drift reports to descriptive information and separately owned examples.

### Fixed
- Keep coverage-report source provenance as SHA-256 digests rather than repeatedly embedding complete source files; immutable source captures remain unchanged.

## Unreleased — 2026-09-17

### Changed
- Capability declarations now author semantics only; publication derives current source locations from validated ownership and collection position while retaining immutable source captures.
- Remove the authored `CapabilityAssertion.origins`, `DivergenceManifestation.origins`/`legacy_refs`, `CapabilitySegment.evidence_refs`, and `VerificationBinding.legacy_sites` constructor fields, with no compatibility aliases.
- Remove `LocalOrigin`, `ProbeEvidence` (including its public capability re-export), `AuthoringBundle`, and the packaged retired-declaration archive. Historical sources remain in Git; live probes and genuine evidence/change capture remain supported.
- Remove the coverage report's `bundles` input/field, JSON `historical_bundles` and its stamp count, segment JSON `evidence_refs`, and historical-wave Markdown output. Existing current-data reports remain available; the new auditing/report-to-site integration is separate backlog work.
- Replace the global divergence list and ID-selected test expectations with physically scoped manifestations and exact target/scenario observer bindings. Upstream issue IDs remain explicit metadata joins only.
- Classify operational expectations only during the selected test call; fixture setup, teardown, and unrelated exception failures remain visible.
- Retain independent native construction and selected materialization observations with source, fixture, layer, stage, and environment coordinates; reject reattachment to changed claim payloads.

## Unreleased — 2026-09-15

### Changed
- Upgrade Ruff to 0.16.8, preserving exact-type capability validation and runtime protocol annotation resolution while clearing source lint findings.
- Require Python 3.12 or later and align optional files dependencies with the supported 26.8 release line.
- Restrict source distributions to portable build inputs.
- Replace the legacy release upload path with isolated candidate verification and separately approved PyPI Trusted Publishing of the exact verified artifacts.
- Retain failed candidates for independent same-artifact ARM64 verification without weakening full public-extra or publication gates.
- Run distribution checks automatically only for PRs targeting `main`; retain manually dispatched checks on `develop` without granting publication authority.

### Added
- Installed wheel/sdist and advertised-extra verification, source-provenance checks, Python-policy enforcement, and retained failed verification evidence.
- Documented installed-artifact hello world and explicit unpublished/publication-gated status.
- Add distinct external native-construction targets to the capability schema, with import-safe Ibis DuckDB/SQLite callable authorities, exact dialect qualification, and a dedicated `native_input` declaration home. Construction observations cannot be attributed to later Mountainash execution; divergence classifications and runtime gates are unchanged.

### Fixed
- Restore capability registration for the Substrait rounding family through its explicit `rounding` domain, including option gates and gate-disabled native probes.
- Narrow `IB-DT-09` to non-local `now()` snapshots on Ibis DuckDB/SQLite; retain passing native-Date `today()` coverage and make the remaining expected failures deterministic with a restored, fixed non-UTC test timezone.
- Stabilize the old-log cleanup regression with a fixed same-day cutoff, preventing midnight-dependent SQLite XPASSes while retaining the strict `IB-DT-13` expectation and original result assertions.
- Remove the optional pytest-mock fixture dependency from both fixed-clock log-filtering tests so they execute in the CI test environment.

## Unreleased — 2026-09-14

### Added
- Scalar and fluent `value_kind`, `boolean_value`, and `text_value` primitives for original-domain classification and explicit Boolean/text projection, including heterogeneous object columns.
- Metadata-only, input-scoped compilation for type-sensitive expressions across standalone, relation, conform, and DAG execution. Schema-specialized native expressions must be recompiled for a different input representation.

### Changed
- Require Ibis 11.0.0 or newer.
- Honor explicit `LiteralNode.dtype` during native literal lowering, preserving typed nulls.
- Prepare capability operand-name indexes, operation/backend predicate buckets, and canonical reporting views once per registry publication instead of rediscovering them during scalar compilation.
- Capability registration and initial loading now publish whole batches atomically: a failure retains the previous data, and failed loads keep rethrowing the original exception. Registration rejects mutable payloads, unsupported dataclass subclasses, and noncanonical Enum value domains.
- Registry snapshots are opaque tokens. Recursive public mutations and first-load queries are rejected; each accessor reads one immutable generation, without compilation-wide transactions or cached input descriptors.

These primitives support consumer-owned normalization and whole-input validity checks; they do not implement Rules policy or change ternary semantics.
