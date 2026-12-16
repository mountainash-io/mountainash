"""Gate-disabled probe of Arrow's decimal round kernels (item 441, upstream-fix monitoring).

The Decimal ``round`` refusal on the Arrow routes exists because the native kernel silently corrupts an
earlier element (``Decimal(2,1) [9.5, 1.0].round(0)`` returns ``[0.0, 1.0]``). These probes run the kernel
with the GATE protection disabled (the gate-only bypass of ``test_edge_cases_numeric.py``) and fail strictly
(XPASS) when Arrow fixes it, so the refusal is removed on evidence, never by neglect.

Removal list when ``test_native_round_does_not_corrupt_earlier_elements`` XPASSes: delete the
``decimal_round_refusal`` registrations in both dialect ``rounding.py`` files, ``_decimal_round_refusal.py``,
``DECIMAL_REFUSAL_REASON`` and the ``ARROW_GATE_ACTIVE`` branches in ``test_round_modes.py``,
``test_decimal_round_sweep.py`` and ``test_arithmetic_essentials.py``, and this file.
The upstream defect has not been filed (owner decision).
"""
from __future__ import annotations

from decimal import Decimal as D

import pyarrow as pa
import pytest

import mountainash as ma
from mountainash.core.backend_detection import native_identity
from mountainash.core.capabilities.policy import (
    CapabilityPolicy, ProtectionMechanism, _new_execution_context,
)
from mountainash.expressions.core.expression_system.expsys_base import get_expression_system
from mountainash.expressions.core.unified_visitor import UnifiedExpressionVisitor
from fixtures.backend_registry import REGISTRY
from fixtures.call_expectations import ARROW_GATE_ACTIVE, expect_call_failure

DIALECTS = ["narwhals-pandas", "narwhals-pyarrow"]
DISCOVERED = "discovered 2026-12-13, pyarrow 26.0.1"
CORRUPTION_REASON = (
    f"Arrow decimal round kernels reset the per-element status: an overflowing first element is silently "
    f"0 ({DISCOVERED}); refused by the declared gate (item 441)"
)


def native_round(route: str, values, arrow_type: pa.DataType, digits: int) -> list:
    """Compile ``round(digits)`` with the GATE disabled and run the native kernel."""
    frame = REGISTRY[route].build_typed(pa.table({"v": pa.array(values, arrow_type)}), "t")
    policy = CapabilityPolicy.checked(mechanisms=frozenset({ProtectionMechanism.MATERIALIZATION}))
    execution_context = _new_execution_context(frame, policy=policy)
    identity = native_identity(frame)
    system = get_expression_system(identity.family)(dialect=identity.dialect, execution_context=execution_context)
    visitor = UnifiedExpressionVisitor(system, input_data=frame, execution_context=execution_context)
    compiled = visitor.visit(ma.col("v").round(digits).node)
    result = frame.select(compiled.alias("r")).to_native()
    column = result["r"]
    return column.to_list() if hasattr(column, "to_list") else result.column("r").to_pylist()


@pytest.mark.parametrize("route", DIALECTS)
def test_native_round_does_not_corrupt_earlier_elements(route):
    """The probe. A proper overflow error for the overflowing element, or the correct values, is a fix."""
    with expect_call_failure(reason=CORRUPTION_REASON, errors=(AssertionError,), when=ARROW_GATE_ACTIVE):
        try:
            got = native_round(route, [D("9.5"), D("1.0")], pa.decimal128(2, 1), 0)
        except pa.lib.ArrowInvalid:
            return
        assert got == [D("10.0"), D("1.0")]
