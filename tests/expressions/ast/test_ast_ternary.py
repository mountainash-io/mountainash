"""AST construction tests for ternary logic API builders."""
import pytest
import mountainash.expressions as ma
from mountainash.expressions.core.expression_nodes import ScalarFunctionNode, FieldReferenceNode, LiteralNode
from mountainash.expressions.core.expression_system.function_keys.enums import FKEY_MOUNTAINASH_SCALAR_TERNARY

class TestTernaryComparisons:
    @pytest.mark.parametrize("method,fkey", [
        ("t_eq", FKEY_MOUNTAINASH_SCALAR_TERNARY.T_EQ),
        ("t_ne", FKEY_MOUNTAINASH_SCALAR_TERNARY.T_NE),
        ("t_gt", FKEY_MOUNTAINASH_SCALAR_TERNARY.T_GT),
        ("t_lt", FKEY_MOUNTAINASH_SCALAR_TERNARY.T_LT),
        ("t_ge", FKEY_MOUNTAINASH_SCALAR_TERNARY.T_GE),
        ("t_le", FKEY_MOUNTAINASH_SCALAR_TERNARY.T_LE),
    ])
    def test_ternary_comparison(self, method, fkey):
        expr = getattr(ma.col("x"), method)(42)
        node = expr._node
        assert isinstance(node, ScalarFunctionNode)
        assert node.function_key == fkey
        assert len(node.arguments) == 2

class TestTernarySetMembership:
    def test_t_is_in(self):
        expr = ma.col("x").t_is_in([1, 2, 3])
        node = expr._node
        assert isinstance(node, ScalarFunctionNode)
        assert node.function_key == FKEY_MOUNTAINASH_SCALAR_TERNARY.T_IS_IN

    def test_t_is_not_in(self):
        expr = ma.col("x").t_is_not_in([1, 2, 3])
        node = expr._node
        assert isinstance(node, ScalarFunctionNode)
        assert node.function_key == FKEY_MOUNTAINASH_SCALAR_TERNARY.T_IS_NOT_IN

class TestTernaryLogic:
    def test_t_and(self):
        expr = ma.col("x").t_gt(10).t_and(ma.col("y").t_lt(20))
        node = expr._node
        assert isinstance(node, ScalarFunctionNode)
        assert node.function_key == FKEY_MOUNTAINASH_SCALAR_TERNARY.T_AND

    def test_t_or(self):
        expr = ma.col("x").t_gt(10).t_or(ma.col("y").t_lt(20))
        node = expr._node
        assert isinstance(node, ScalarFunctionNode)
        assert node.function_key == FKEY_MOUNTAINASH_SCALAR_TERNARY.T_OR

    def test_t_not(self):
        expr = ma.col("x").t_gt(10).t_not()
        node = expr._node
        assert isinstance(node, ScalarFunctionNode)
        assert node.function_key == FKEY_MOUNTAINASH_SCALAR_TERNARY.T_NOT
        assert len(node.arguments) == 1

    def test_t_xor(self):
        expr = ma.col("x").t_gt(10).t_xor(ma.col("y").t_lt(20))
        node = expr._node
        assert isinstance(node, ScalarFunctionNode)
        assert node.function_key == FKEY_MOUNTAINASH_SCALAR_TERNARY.T_XOR

    def test_t_xor_parity(self):
        expr = ma.col("x").t_gt(10).t_xor_parity(ma.col("y").t_lt(20))
        node = expr._node
        assert isinstance(node, ScalarFunctionNode)
        assert node.function_key == FKEY_MOUNTAINASH_SCALAR_TERNARY.T_XOR_PARITY

class TestTernaryBooleanizers:
    @pytest.mark.parametrize("method,fkey", [
        ("t_is_true", FKEY_MOUNTAINASH_SCALAR_TERNARY.IS_TRUE),
        ("t_is_false", FKEY_MOUNTAINASH_SCALAR_TERNARY.IS_FALSE),
        ("t_is_unknown", FKEY_MOUNTAINASH_SCALAR_TERNARY.IS_UNKNOWN),
        ("t_is_known", FKEY_MOUNTAINASH_SCALAR_TERNARY.IS_KNOWN),
        ("t_maybe_true", FKEY_MOUNTAINASH_SCALAR_TERNARY.MAYBE_TRUE),
        ("t_maybe_false", FKEY_MOUNTAINASH_SCALAR_TERNARY.MAYBE_FALSE),
    ])
    def test_booleanizer(self, method, fkey):
        ternary_expr = ma.col("x").t_gt(10)
        expr = getattr(ternary_expr, method)()
        node = expr._node
        assert isinstance(node, ScalarFunctionNode)
        assert node.function_key == fkey
        assert len(node.arguments) == 1

class TestTernaryConversion:
    def test_to_ternary(self):
        expr = ma.col("x").gt(10).to_ternary()
        node = expr._node
        assert isinstance(node, ScalarFunctionNode)
        assert node.function_key == FKEY_MOUNTAINASH_SCALAR_TERNARY.TO_TERNARY
        assert len(node.arguments) == 1


class TestBooleanLiteralOperands:
    @pytest.mark.parametrize("literal,expected", [(True, 1), (False, -1), (ma.lit(True), 1), (ma.lit(False), -1)])
    def test_boolean_literal_operand_becomes_a_ternary_value_at_build_time(self, literal, expected):
        node = ma.col("x").t_gt(10).t_and(literal)._node
        right = node.arguments[1]
        assert isinstance(right, LiteralNode)
        assert right.value == expected and type(right.value) is int

    def test_literal_first_operand_is_coerced_too(self):
        node = ma.lit(False).t_or(ma.col("x").t_gt(10))._node
        assert isinstance(node.arguments[0], LiteralNode) and node.arguments[0].value == -1

    def test_comparison_operands_and_non_boolean_literals_are_untouched(self):
        eq = ma.col("flag").t_eq(ma.lit(True))._node
        assert eq.arguments[1].value is True
        kept = ma.col("x").t_gt(10).t_and(1)._node
        assert kept.arguments[1].value == 1 and type(kept.arguments[1].value) is int
        none = ma.col("x").t_gt(10).t_and(None)._node
        assert none.arguments[1].value is None


TERNARY_OPERAND = FKEY_MOUNTAINASH_SCALAR_TERNARY.TERNARY_OPERAND


class TestTernaryOperandCoercion:
    def test_bare_column_operands_are_wrapped_in_the_operand_marker(self):
        node = ma.col("a").t_and(ma.col("b"))._node
        left, right = node.arguments
        for wrapped, name in ((left, "a"), (right, "b")):
            assert isinstance(wrapped, ScalarFunctionNode) and wrapped.function_key == TERNARY_OPERAND
            assert isinstance(wrapped.arguments[0], FieldReferenceNode) and wrapped.arguments[0].field == name

    @pytest.mark.parametrize("method", ["t_not", "t_and", "t_or", "t_xor", "t_xor_parity"])
    def test_every_logic_operator_wraps_a_bare_first_operand(self, method):
        bare = ma.col("a")
        node = bare.t_not()._node if method == "t_not" else getattr(bare, method)(ma.always_true())._node
        assert node.arguments[0].function_key == TERNARY_OPERAND

    def test_single_operand_form_returns_the_marker(self):
        assert ma.col("a").t_and()._node.function_key == TERNARY_OPERAND

    def test_sentinel_declaration_survives_inside_the_marker(self):
        node = ma.t_col("a", unknown={-1}).t_and(ma.always_true())._node
        assert node.arguments[0].arguments[0].unknown_values == {-1}

    def test_native_operands_are_wrapped_in_the_marker_too(self):
        native = ma.native(object())  # opaque native value: only the node shape is under test
        node = ma.col("a").t_gt(1).t_and(native)._node
        marker = node.arguments[1]
        assert marker.function_key == TERNARY_OPERAND
        assert isinstance(marker.arguments[0], LiteralNode) and marker.arguments[0].is_native

    def test_ternary_results_and_boolean_results_are_not_wrapped_in_the_marker(self):
        already = ma.col("x").t_gt(1).t_and(ma.always_true())._node
        assert already.arguments[0].function_key == FKEY_MOUNTAINASH_SCALAR_TERNARY.T_GT
        boolean = ma.col("x").eq(True).t_and(ma.always_true())._node
        assert boolean.arguments[0].function_key == FKEY_MOUNTAINASH_SCALAR_TERNARY.TO_TERNARY
        assert boolean.arguments[0].arguments[0].function_key != FKEY_MOUNTAINASH_SCALAR_TERNARY.TO_TERNARY
