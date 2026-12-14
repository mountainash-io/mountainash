"""Input-scoped metadata resolution and native expression lowering state."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator

from mountainash.core.dtypes.metadata import FixedResultType, OperandType, PreserveResultType
from mountainash.core.types import BackendCapabilityError


@dataclass(frozen=True)
class ResolvedOperand:
    """An operand descriptor paired with backend-owned native dtype evidence."""

    descriptor: OperandType
    native_dtype: Any = None


@dataclass
class _Scope:
    """Compiler evidence and native lowerings owned by one input lifetime."""

    input_data: Any
    resolved: dict[int, tuple[Any, ResolvedOperand]] = field(default_factory=dict)
    lowered: dict[tuple[int, int, int, int], tuple[Any, Any, Any, Any]] | None = None


class TypeContext:
    """Lazily resolve AST identity metadata in one native input scope."""

    def __init__(self, backend: Any, native_expression: Any = None) -> None:
        self.backend = backend
        self._native_expression = native_expression
        self._scopes: list[_Scope] = []

    @property
    def active(self) -> bool:
        """Whether resolution currently has a native input scope."""
        return bool(self._scopes)

    @contextmanager
    def input_scope(self, input_data: Any) -> Iterator[None]:
        self._scopes.append(_Scope(input_data))
        try:
            yield
        finally:
            self._scopes.pop()

    def resolve(self, node: Any) -> OperandType:
        return self.resolve_native(node).descriptor

    def native_dtype(self, node: Any) -> Any:
        return self.resolve_native(node).native_dtype

    def cached_native(self, node: Any) -> ResolvedOperand | None:
        """Return already-required metadata without starting a resolution pass."""
        if not self._scopes:
            return None
        cached = self._scopes[-1].resolved.get(id(node))
        if cached is not None and cached[0] is node:
            return cached[1]
        return None

    def resolve_native(self, node: Any) -> ResolvedOperand:
        scope = self._scope_for(node)
        cached = scope.resolved.get(id(node))
        if cached is not None and cached[0] is node:
            return cached[1]
        resolved = self._resolve_uncached(node, scope.input_data)
        scope.resolved[id(node)] = (node, resolved)
        return resolved

    def _scope_for(self, node: Any) -> _Scope:
        if self._scopes and self._scopes[-1].input_data is not None:
            return self._scopes[-1]
        raise self._unresolved(node, "no native input scope is bound")

    def resolve_declared_native(self, node: Any) -> ResolvedOperand | None:
        """Resolve only metadata declared by the AST without native inference."""
        if not self._scopes:
            return None
        scope = self._scopes[-1]
        if scope.input_data is None:
            return None
        cached = scope.resolved.get(id(node))
        if cached is not None and cached[0] is node:
            return cached[1]
        resolved = self._resolve_declared_uncached(node, scope.input_data)
        if resolved is not None:
            scope.resolved[id(node)] = (node, resolved)
        return resolved

    def _resolve_declared_uncached(
        self, node: Any, input_data: Any
    ) -> ResolvedOperand | None:
        from mountainash.expressions.core.expression_nodes import (
            CastNode,
            FieldReferenceNode,
            IfThenNode,
            LiteralNode,
            ScalarFunctionNode,
        )

        if isinstance(node, FieldReferenceNode):
            return self.backend.field_operand_type(input_data, node.field)
        if isinstance(node, LiteralNode):
            from mountainash.core.value_classification import ValueKind, value_kind
            from mountainash.core.dtypes import SchemaTypeStatus
            if node.dtype in (None, SchemaTypeStatus.UNKNOWN) and value_kind(node.value) is ValueKind.UNSUPPORTED:
                return None
            return self.backend.literal_operand_type(node.value, node.dtype)
        if isinstance(node, CastNode):
            return self._cast_result_type(node, declared_only=True)
        if isinstance(node, IfThenNode):
            branches = [result for _, result in node.conditions] + [node.else_clause]
            resolved = [self.resolve_declared_native(branch) for branch in branches]
            if any(item is None for item in resolved):
                return None
            concrete = [
                item
                for item in resolved
                if item.descriptor.logical_kind != "null"
            ]
            if concrete and any(
                item.descriptor.logical_kind != concrete[0].descriptor.logical_kind
                for item in concrete[1:]
            ):
                return None
            return self._common_result_type(branches, conditional=True)
        if isinstance(node, ScalarFunctionNode):
            return self._declared_scalar_result_type(node)
        return None

    def _resolve_uncached(self, node: Any, input_data: Any) -> ResolvedOperand:
        from mountainash.expressions.core.expression_nodes import (
            CastNode,
            FieldReferenceNode,
            IfThenNode,
            LiteralNode,
            ScalarFunctionNode,
        )

        if isinstance(node, FieldReferenceNode):
            return self.backend.field_operand_type(input_data, node.field)
        if isinstance(node, LiteralNode):
            return self.backend.literal_operand_type(node.value, node.dtype)
        if isinstance(node, CastNode):
            return self._cast_result_type(node)
        if isinstance(node, IfThenNode):
            return self._common_result_type(
                [result for _, result in node.conditions] + [node.else_clause],
                conditional=True,
            )
        if isinstance(node, ScalarFunctionNode):
            return self._scalar_result_type(node, input_data)
        if self._native_expression is not None:
            return self._infer_native(node, input_data)
        raise self._unresolved(node, f"no metadata-only resolver for {type(node).__name__}")

    def _infer_native(self, node: Any, input_data: Any) -> ResolvedOperand:
        """Infer a computed node natively (a zero-row schema where the backend trusts it).

        A backend that declares aggregate results does not evaluate an expression with an aggregate or
        window beneath it, even over zero rows: its kind follows from its operands' kinds.
        """
        if self.backend.declares_aggregate_results and self._contains_aggregate(node):
            return self._structural_result(node)
        return self.backend.infer_expression_operand_type(input_data, self._native_expression(node))

    def _structural_result(self, node: Any) -> ResolvedOperand:
        """Propagate operand metadata through an enclosing expression of an aggregate; no row is evaluated.

        Operands resolve by declaration (leaves, casts), by the declared aggregate result kind, or by this
        rule recursively; the function's result kind then follows per function (``structural_kinds``).
        The Decimal refusal belongs to the final operand's kind, not to leaves: ``d * f.mean()`` is a
        float. A function without a rule is unresolved, never given a guessed kind.
        """
        from mountainash.expressions.core.expression_nodes import OverNode, ScalarFunctionNode
        from mountainash.expressions.core.unified_visitor.structural_kinds import function_kind

        if isinstance(node, OverNode):
            return self.resolve_native(node.expression)
        if not isinstance(node, ScalarFunctionNode):
            raise self._unresolved(node, f"no structural result rule for {type(node).__name__}")
        operands = [self.resolve_native(argument) for argument in node.arguments]
        kinds = [item.descriptor.logical_kind for item in operands if item.descriptor.logical_kind != "null"]
        kind = function_kind(node.function_key, kinds)
        if kind is None:
            raise self._unresolved(
                node, f"no structural result rule for {node.function_key.name.lower()} of {sorted(set(kinds))!r}"
            )
        return self.backend.result_of_kind(kind, operands)

    @staticmethod
    def _contains_aggregate(node: Any) -> bool:
        from mountainash.expressions.core.expression_nodes import OverNode
        from mountainash.expressions.core.expression_system.function_keys.enums import (
            FKEY_SUBSTRAIT_SCALAR_AGGREGATE,
        )
        from mountainash.relations.core.unified_visitor.relation_visitor import _expression_children

        stack = [node]
        while stack:
            current = stack.pop()
            if isinstance(current, OverNode) or isinstance(
                getattr(current, "function_key", None), FKEY_SUBSTRAIT_SCALAR_AGGREGATE
            ):
                return True
            stack.extend(_expression_children(current))
        return False

    def _cast_result_type(self, node: Any, *, declared_only: bool = False) -> ResolvedOperand | None:
        from mountainash.core.dtypes import (
            DecimalDtype, MountainashDtype, SchemaTypeStatus, dtype_is_complete,
            registry, resolve_dtype_parameters,
        )
        from mountainash.core.dtypes.canonical import PARAMETERIZED_DTYPES

        target = node.target_type
        source = self.cached_native(node.input)
        if source is None and isinstance(target, (*PARAMETERIZED_DTYPES, DecimalDtype)):
            if dtype_is_complete(target) or target.native is not None:
                return self.backend.cast_operand_type(target, None)
        if source is None:
            try:
                source = (
                    self.resolve_declared_native(node.input) if declared_only
                    else self.resolve_native(node.input)
                )
            except BackendCapabilityError:
                # An explicit numeric cast declares its own kind: the source need not be resolvable.
                declared = self._numeric_cast_target(target)
                if declared is None:
                    raise
                return declared
        if source is None or target is SchemaTypeStatus.UNKNOWN:
            return source
        if source.native_dtype is not None and (
            target is MountainashDtype.TIMESTAMP
            or target is MountainashDtype.DURATION
            or isinstance(target, PARAMETERIZED_DTYPES)
        ):
            target = resolve_dtype_parameters(target, registry.from_native(source.native_dtype))
        return self.backend.cast_operand_type(target, source.descriptor)

    def _numeric_cast_target(self, target: Any) -> ResolvedOperand | None:
        """The resolved kind of a cast to a plain float or integer dtype, from the declaration alone."""
        from mountainash.core.dtypes import MountainashDtype, SchemaTypeStatus

        if target is SchemaTypeStatus.UNKNOWN or not isinstance(target, MountainashDtype):
            return None
        resolved = self.backend.cast_operand_type(target, None)
        if resolved.descriptor.logical_kind in {"float", "integer"}:
            return resolved
        return None

    def _scalar_result_type(self, node: Any, input_data: Any) -> ResolvedOperand:
        from mountainash.expressions.core.expression_system.function_keys.enums import (
            FKEY_SUBSTRAIT_SCALAR_AGGREGATE,
            FKEY_SUBSTRAIT_SCALAR_COMPARISON,
        )
        from mountainash.expressions.core.expression_system.function_mapping.registry import (
            ExpressionFunctionRegistry,
        )

        if node.function_key is FKEY_SUBSTRAIT_SCALAR_COMPARISON.COALESCE:
            return self._common_result_type(node.arguments, conditional=False)

        definition = ExpressionFunctionRegistry.get(node.function_key)
        rule = definition.result_type
        if isinstance(rule, FixedResultType):
            input_type = None
            if definition.type_arguments:
                argument = self._argument_by_name(
                    definition.protocol_method,
                    node.arguments,
                    definition.type_arguments[0],
                )
                input_type = self.resolve_native(argument)
            return self.backend.fixed_result_type(
                rule.logical_kind, rule.nullable, input_type, node
            )
        if isinstance(rule, PreserveResultType):
            argument = self._argument_by_name(
                definition.protocol_method, node.arguments, rule.argument
            )
            resolved = self.resolve_native(argument)
            if (
                rule.require_kind is not None
                and resolved.descriptor.logical_kind != rule.require_kind
            ):
                raise self._unresolved(
                    node,
                    f"{node.function_key} preserves only {rule.require_kind!r} operands",
                )
            return self.backend.preserve_result_type(resolved)
        if (
            isinstance(node.function_key, FKEY_SUBSTRAIT_SCALAR_AGGREGATE)
            and self.backend.declares_aggregate_results
        ):
            from mountainash.expressions.core.unified_visitor.structural_kinds import aggregate_kind

            argument_kind = (
                self.resolve_native(node.arguments[0]).descriptor.logical_kind if node.arguments else None
            )
            kind = aggregate_kind(node.function_key.name, argument_kind)
            if kind is None:
                raise self._unresolved(
                    node, f"no declared result kind for {node.function_key.name.lower()} of {argument_kind!r}"
                )
            return self.backend.result_of_kind(kind, [])
        if self._native_expression is not None:
            return self._infer_native(node, input_data)
        raise self._unresolved(node, f"{node.function_key} has no metadata-only result rule")

    def _declared_scalar_result_type(
        self, node: Any
    ) -> ResolvedOperand | None:
        from mountainash.expressions.core.expression_system.function_keys.enums import (
            FKEY_SUBSTRAIT_SCALAR_COMPARISON,
        )
        from mountainash.expressions.core.expression_system.function_mapping.registry import (
            ExpressionFunctionRegistry,
        )

        if node.function_key is FKEY_SUBSTRAIT_SCALAR_COMPARISON.COALESCE:
            if any(
                self.resolve_declared_native(argument) is None
                for argument in node.arguments
            ):
                return None
            return self._common_result_type(node.arguments, conditional=False)

        definition = ExpressionFunctionRegistry.get(node.function_key)
        rule = definition.result_type
        if isinstance(rule, FixedResultType):
            input_type = None
            if definition.type_arguments:
                argument = self._argument_by_name(
                    definition.protocol_method,
                    node.arguments,
                    definition.type_arguments[0],
                )
                input_type = self.resolve_declared_native(argument)
                if input_type is None:
                    return None
            return self.backend.fixed_result_type(
                rule.logical_kind, rule.nullable, input_type, node
            )
        if isinstance(rule, PreserveResultType):
            argument = self._argument_by_name(
                definition.protocol_method, node.arguments, rule.argument
            )
            resolved = self.resolve_declared_native(argument)
            if resolved is None:
                return None
            if (
                rule.require_kind is not None
                and resolved.descriptor.logical_kind != rule.require_kind
            ):
                raise self._unresolved(
                    node,
                    f"{node.function_key} preserves only {rule.require_kind!r} operands",
                )
            return self.backend.preserve_result_type(resolved)
        return None

    def _argument_by_name(self, method: Any, arguments: list[Any], name: str) -> Any:
        from mountainash.expressions.core.unified_visitor.visitor import (
            _param_name_for,
            _protocol_sig_params,
        )

        for index, argument in enumerate(arguments):
            if _param_name_for(_protocol_sig_params(method), index) == name:
                return argument
        raise self._unresolved(method, f"required operand {name!r} is not bound")

    def _common_result_type(
        self, nodes: list[Any], *, conditional: bool
    ) -> ResolvedOperand:
        resolved = [self.resolve_native(node) for node in nodes]
        concrete_pairs = [
            (node, item)
            for node, item in zip(nodes, resolved, strict=True)
            if item.descriptor.logical_kind != "null"
        ]
        if not concrete_pairs:
            return self.backend.fixed_result_type("null", True)
        concrete_nodes = [node for node, _ in concrete_pairs]
        concrete = [item for _, item in concrete_pairs]
        kinds = {item.descriptor.logical_kind for item in concrete}
        if kinds == {"integer", "float"}:
            # Numeric promotion: an integer beside a float is a float; the float operands lead.
            order = sorted(range(len(concrete)), key=lambda i: concrete[i].descriptor.logical_kind != "float")
            concrete = [concrete[i] for i in order]
            concrete_nodes = [concrete_nodes[i] for i in order]
            kinds = {"float"}
        if len(kinds) != 1:
            raise self._unresolved(nodes[0], "branches have no common concrete logical kind")
        nullable = any(item.descriptor.nullable is not False for item in resolved)
        has_literal_null = any(
            item.descriptor.logical_kind == "null" for item in resolved
        )
        has_nullable_storage = any(
            item.descriptor.storage_kind in {"pandas_nullable", "pandas_arrow"}
            for item in resolved
        )
        return self.backend.common_result_type(
            concrete,
            nullable,
            composition="conditional" if conditional else "coalesce",
            concrete_nodes=concrete_nodes,
            has_literal_null=has_literal_null,
            has_nullable_storage=has_nullable_storage,
        )

    @staticmethod
    def is_null_scalar(node: Any) -> bool:
        """Recognize literal absence through preserve wrappers without inference."""
        from mountainash.core.value_classification import ValueKind, value_kind
        from mountainash.expressions.core.expression_nodes import LiteralNode, ScalarFunctionNode
        from mountainash.expressions.core.expression_system.function_mapping.registry import (
            ExpressionFunctionRegistry,
        )

        if isinstance(node, LiteralNode):
            return not node.is_native and value_kind(node.value) is ValueKind.ABSENT
        if (
            isinstance(node, ScalarFunctionNode)
            and node.function_key is not None
            and len(node.arguments) == 1
        ):
            rule = ExpressionFunctionRegistry.get(node.function_key).result_type
            return (
                isinstance(rule, PreserveResultType)
                and rule.require_kind is None
                and TypeContext.is_null_scalar(node.arguments[0])
            )
        return False

    def _unresolved(self, node: Any, detail: str) -> BackendCapabilityError:
        return BackendCapabilityError(
            f"operand metadata is unresolved: {detail}",
            backend=self.backend.BACKEND_NAME,
            function_key=getattr(node, "function_key", None),
        )
