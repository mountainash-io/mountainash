"""Narwhals Expr.round has no mode (narwhals#3698): refuse half_away_from_zero and to_zero."""
from __future__ import annotations

from mountainash.core.capabilities.applicability import unbounded
from mountainash.core.capabilities.declarations import (
    CapabilityInformation, CapabilityKey, CapabilityPolicyRule, CapabilitySegment,
    Domain, QualifiedInformationKey, Selector,
)
from mountainash.core.capabilities.identity import Scope
from mountainash.core.capabilities.schema import (
    CapabilityLevel, Clause, ClauseOp, InformationLayer, PolicyAction, PolicyConsumer, Predicate,
)
from mountainash.expressions.core.expression_system.function_keys.enums import FKEY_SUBSTRAIT_SCALAR_ROUNDING

MESSAGE = (
    "Narwhals Expr.round has no rounding mode (narwhals#3698): round(decimals) and "
    "mode='half_to_even' are supported; mode='half_away_from_zero' and mode='to_zero' are refused."
)
def _key(operation) -> CapabilityKey:
    return CapabilityKey(
        operation, "rounding",
        Selector("predicate", Predicate((
            Clause("rounding", ClauseOp.IN, frozenset({"half_away_from_zero", "to_zero"})),
        ))),
    )


KEY = _key(FKEY_SUBSTRAIT_SCALAR_ROUNDING.ROUND)


def round_mode_refusal(scope: Scope, operation=FKEY_SUBSTRAIT_SCALAR_ROUNDING.ROUND):
    """The mode refusal for ``operation`` (``ROUND``, or conform's internal ``DECIMAL_RESCALE_ROUND``)."""
    key = _key(operation) if operation is not FKEY_SUBSTRAIT_SCALAR_ROUNDING.ROUND else KEY
    information = CapabilityInformation(
        key=key, layer=InformationLayer.PUBLIC, level=CapabilityLevel.UNSUPPORTED,
        message=MESSAGE, issue="NW-MATH-11", applicability=unbounded,
    )
    policy = CapabilityPolicyRule(
        key=key, level=CapabilityLevel.UNSUPPORTED, message=MESSAGE,
        consumer=PolicyConsumer.GATE, action=PolicyAction.BLOCK,
        information=QualifiedInformationKey(scope, key, InformationLayer.PUBLIC),
        applicability=unbounded,
    )
    return information, policy


def round_mode_refusal_segment(scope: Scope) -> CapabilitySegment:
    information, policy = round_mode_refusal(scope)
    return CapabilitySegment(domain=Domain.ROUNDING, information=(information,), policies=(policy,))
