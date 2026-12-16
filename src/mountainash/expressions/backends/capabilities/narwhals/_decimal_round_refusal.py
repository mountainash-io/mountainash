"""Arrow's decimal round kernels lose overflow status (item 441): refuse Decimal round on the Arrow routes."""
from __future__ import annotations

from mountainash.core.capabilities.applicability import Applicability, CoordinateConstraint, Region
from mountainash.core.capabilities.declarations import (
    CapabilityInformation, CapabilityKey, CapabilityPolicyRule, QualifiedInformationKey, Selector,
)
from mountainash.core.capabilities.identity import Scope
from mountainash.core.capabilities.schema import (
    CapabilityLevel, Clause, ClauseOp, InformationLayer, PolicyAction, PolicyConsumer, Predicate,
)
from mountainash.expressions.core.expression_system.function_keys.enums import FKEY_SUBSTRAIT_SCALAR_ROUNDING

MESSAGE = (
    "round() of a Decimal operand is refused on pandas, Narwhals-pandas and Narwhals-PyArrow (pyarrow>=26.0.0): "
    "Arrow's decimal round keeps the input precision and loses the overflow status, so a carry into a new digit "
    "(Decimal(2,1) [9.5, 1.0].round(0)) silently returns 0 and negative digits beyond precision - scale raise "
    "ArrowInvalid (mountainash item 441). Use a Polars or Ibis route for Decimal rounding, or cast to float first."
)
KEY = CapabilityKey(
    FKEY_SUBSTRAIT_SCALAR_ROUNDING.ROUND, "x",
    Selector("predicate", Predicate((Clause("__operand_types__.x.logical_kind", ClauseOp.EQ, "decimal"),))),
)
APPLICABILITY = Applicability((Region((CoordinateConstraint("package", "pyarrow", specifier=">=26.0.0"),)),))


def decimal_round_refusal(scope: Scope):
    """The Decimal-kind GATE/BLOCK pair for ``scope`` (a concrete Narwhals dialect), open-ended from pyarrow 26."""
    information = CapabilityInformation(
        key=KEY, layer=InformationLayer.PUBLIC, level=CapabilityLevel.UNSUPPORTED,
        message=MESSAGE, applicability=APPLICABILITY,
    )
    policy = CapabilityPolicyRule(
        key=KEY, level=CapabilityLevel.UNSUPPORTED, message=MESSAGE,
        consumer=PolicyConsumer.GATE, action=PolicyAction.BLOCK,
        information=QualifiedInformationKey(scope, KEY, InformationLayer.PUBLIC),
        applicability=APPLICABILITY,
    )
    return information, policy
