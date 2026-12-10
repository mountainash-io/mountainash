"""AST construction tests for scalar rounding API builders."""

import pytest
import mountainash.expressions as ma
from mountainash.expressions.core.expression_nodes import ScalarFunctionNode, FieldReferenceNode
from mountainash.expressions.core.expression_system.function_keys.enums import FKEY_SUBSTRAIT_SCALAR_ROUNDING


class TestRoundingMethods:
    """Test that rounding methods create correct ScalarFunctionNode."""

    def test_round(self):
        expr = ma.col("x").round(2)
        node = expr._node
        assert isinstance(node, ScalarFunctionNode)
        assert node.function_key == FKEY_SUBSTRAIT_SCALAR_ROUNDING.ROUND
        assert len(node.arguments) == 1
        assert isinstance(node.arguments[0], FieldReferenceNode)
        assert node.options == {"s": 2}

    def test_ceil(self):
        expr = ma.col("x").ceil()
        node = expr._node
        assert isinstance(node, ScalarFunctionNode)
        assert node.function_key == FKEY_SUBSTRAIT_SCALAR_ROUNDING.CEIL
        assert len(node.arguments) == 1
        assert isinstance(node.arguments[0], FieldReferenceNode)

    def test_floor(self):
        expr = ma.col("x").floor()
        node = expr._node
        assert isinstance(node, ScalarFunctionNode)
        assert node.function_key == FKEY_SUBSTRAIT_SCALAR_ROUNDING.FLOOR
        assert len(node.arguments) == 1
        assert isinstance(node.arguments[0], FieldReferenceNode)


class TestRoundMode:
    def test_default_has_no_rounding_option(self):
        assert ma.col("x").round(2)._node.options == {"s": 2}

    @pytest.mark.parametrize("mode", ["half_to_even", "half_away_from_zero", "to_zero"])
    def test_mode_is_stored_as_rounding_option(self, mode):
        assert ma.col("x").round(2, mode=mode)._node.options == {"s": 2, "rounding": mode}

    def test_mode_without_decimals_defaults_s_to_zero(self):
        assert ma.col("x").round(mode="to_zero")._node.options == {"s": 0, "rounding": "to_zero"}

    def test_unknown_mode_raises_invalid_option(self):
        from mountainash.core.errors import InvalidOptionValueError
        with pytest.raises(InvalidOptionValueError, match="half_to_even"):
            ma.col("x").round(2, mode="banker")

    def test_expression_mode_is_type_error(self):
        with pytest.raises(TypeError, match="raw Python values"):
            ma.col("x").round(2, mode=ma.lit("to_zero"))
