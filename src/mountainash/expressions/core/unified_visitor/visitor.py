"""Unified expression visitor for Substrait-aligned nodes.

This module provides a single visitor that handles all node types,
replacing the previous category-specific visitors (BooleanExpressionVisitor,
ArithmeticExpressionVisitor, etc.).

The visitor:
1. Traverses the expression tree
2. Resolves function definitions from the registry
3. Calls the appropriate backend method for each operation
"""

from __future__ import annotations
from contextlib import contextmanager
from dataclasses import replace
from enum import Enum
from functools import lru_cache
import inspect
from typing import Any, TYPE_CHECKING, Iterator

from ..expression_nodes import (
    ExpressionNode,
    LiteralNode,
    FieldReferenceNode,
    ScalarFunctionNode,
    IfThenNode,
    CastNode,
    SingularOrListNode,
    WindowFunctionNode,
    OverNode,
)
from ..expression_system.function_mapping.registry import ExpressionFunctionRegistry as FunctionRegistry
from mountainash.core.capabilities.predicates import (
    WINDOW_ROOT,
    frame_empty_is_null,
    is_frame_sensitive_operation,
    is_rank_family_operation,
    is_window_operation,
)
from mountainash.core.capabilities.schema import PolicyConsumer
from .type_context import TypeContext
from mountainash.core.lowering_reuse import (
    DEFERRED_ONLY,
    fold_lowering,
    selected_lowering,
)

# Alias for compatibility
SubstraitNode = ExpressionNode


@lru_cache(maxsize=None)
def _protocol_sig_params(protocol_method: Any) -> tuple:
    """Protocol parameters (minus ``self``) for a protocol method.

    ``protocol_method`` is the stable per-operation object stored on the
    registry's function def, so it is a sound cache key: the same operation
    resolves the same method object on every dispatch. Caching here avoids
    re-running ``inspect.signature`` on every ``_gate_and_resolve_args`` call.
    """
    return tuple(p for p in inspect.signature(protocol_method).parameters.values() if p.name != "self")


def _param_name_for(sig_params: tuple, index: int) -> str | None:
    """Map an emitted argument's position to its protocol parameter name.

    Every index at or after the VAR_POSITIONAL parameter (if any) maps to
    that parameter's name — not just an exact index match — so a variadic
    parameter followed by trailing named parameters (``is_in``'s
    ``(needle, /, *haystack, unknown_values=None, member_unknown_values=None)``,
    ``concat``'s ``(*input, null_handling=None)``) correctly maps every
    variadic member, however many there are, instead of silently drifting
    into the trailing parameter names once the index exceeds
    ``len(sig_params)``.
    """
    var_positional_idx = next(
        (i for i, p in enumerate(sig_params) if p.kind is inspect.Parameter.VAR_POSITIONAL),
        None,
    )
    if var_positional_idx is not None and index >= var_positional_idx:
        return sig_params[var_positional_idx].name
    if index < len(sig_params):
        return sig_params[index].name
    return None

class _CallOperandResolver:
    """Resolve one call's operands without recompiling native expressions."""

    def __init__(self, visitor, function_key, arguments, compiled_arguments) -> None:
        self._visitor = visitor
        self._function_key = function_key
        self._arguments = arguments
        self._compiled_arguments = compiled_arguments
        self._native: dict[int, Any] = {}

    def __len__(self) -> int:
        return len(self._arguments)

    def _track_native_value(self, value):
        if self._visitor._is_backend_expression(value):
            fold_lowering(self._visitor, DEFERRED_ONLY)

    def body_compiler(self, index: int):
        """Visit a scoped operand afresh after the backend binds its element."""
        argument = self._arguments[index]
        def compile_body():
            if isinstance(argument, ExpressionNode):
                return self._visitor.visit(argument)
            self._track_native_value(argument)
            return argument

        return compile_body

    def native(self, index: int) -> Any:
        """Return the native operand, compiling at most once."""
        if index not in self._native:
            argument = self._arguments[index]
            if self._compiled_arguments is not None and index in self._compiled_arguments:
                value = self._compiled_arguments[index]
            else:
                value = (
                    self._visitor.visit(argument)
                    if isinstance(argument, ExpressionNode)
                    else argument
                )
                if not isinstance(argument, ExpressionNode):
                    self._track_native_value(value)
            self._native[index] = value
        return self._native[index]

    def raw_literal_or_native(self, index: int) -> Any:
        """Use an ordinary literal raw; preserve every other operand as native."""
        argument = self._arguments[index]
        if (
            isinstance(argument, LiteralNode)
            and not argument.is_native
            and not self._visitor._is_backend_expression(argument.value)
        ):
            return argument.value
        return self.native(index)

    def resolved_type(self, index: int) -> Any:
        """Resolve one operand's metadata in the active input scope.

        Metadata only (item 67): the scope-bound ``TypeContext`` reads native schema /
        expression types, never rows. Raises ``BackendCapabilityError`` when no input
        scope is bound, when the operand has no metadata-only resolution, or when the
        argument is not an AST node.
        """
        argument = self._arguments[index]
        if not isinstance(argument, ExpressionNode):
            raise self._visitor.type_context._unresolved(
                self._function_key, f"operand {index} is a native value with no AST metadata"
            )
        return self._visitor.type_context.resolve_native(argument)

    def raw_literal(self, index: int, message: str) -> Any:
        """Require a raw literal for a backend intrinsic scalar parameter."""
        argument = self._arguments[index]
        if not isinstance(argument, ExpressionNode):
            self._track_native_value(argument)
            return argument
        if (
            isinstance(argument, LiteralNode)
            and not argument.is_native
            and not self._visitor._is_backend_expression(argument.value)
        ):
            return argument.value
        if isinstance(argument, LiteralNode):
            self.native(index)
        from mountainash.core.types import BackendCapabilityError

        raise BackendCapabilityError(
            message,
            backend=self._visitor.backend.BACKEND_NAME,
            function_key=self._function_key,
        )


if TYPE_CHECKING:
    from ...types import SupportedExpressions


class UnifiedExpressionVisitor:
    """Single visitor that compiles all Substrait-aligned nodes to backend expressions.

    This visitor replaces the 12+ category-specific visitors with a single
    implementation that:
    - Derives method names from function_key enum values
    - Recursively visits child nodes
    - Calls backend methods with resolved arguments

    Example:
        >>> visitor = UnifiedExpressionVisitor(polars_expression_system)
        >>> backend_expr = visitor.visit(node)
    """

    def __init__(
        self,
        expression_system: Any,
        *,
        execution_context: Any,
        diagnostic_trace: Any = None,
        conform_node_id: str | None = None,
        input_data: Any = None,
    ) -> None:
        """Initialize the visitor with a backend expression system.

        ``diagnostic_trace`` is supplied only by relation conform
        compilation. Keeping it optional preserves standalone expression
        compilation exactly as before.
        """
        self.backend = expression_system
        self.execution_context = execution_context
        self.diagnostic_trace = diagnostic_trace
        self.conform_node_id = conform_node_id
        self.raising_diagnostic = None
        self._input_data = input_data
        self.type_context = TypeContext(expression_system, self.visit)
        self._over_window_spec = None
        self._rank_family_seen = False
        self._rank_frame_mix = False
        self._frame_leaf_depth = 0
        self.reusable_lowering = True
        self.repeatable_result = True
        # Discovery is the execution context factory's job (T06): every
        # caller now constructs an already-prepared execution_context
        # before this visitor, and _prepare_capability_context() already
        # loads declarations exactly when some consumer demands them --
        # this constructor must not repeat that discovery independently
        # (T08 item 13), or a `trusted()`/no-demand caller would still
        # force a cold registry to load its optional declaration source.

    @contextmanager
    def input_scope(self, native_input: Any) -> Iterator[None]:
        """Bind one native relation/frame as metadata-only compilation context."""
        with self.type_context.input_scope(native_input):
            yield

    def resolve_operand_type(self, node: ExpressionNode) -> Any:
        """Resolve a node descriptor from the current scope for compiler use."""
        return self.type_context.resolve(node)

    def _is_backend_expression(self, value: Any) -> bool:
        """Check if a value is already a backend expression.

        This detects native expressions that should be passed through
        without wrapping in lit().

        Args:
            value: Value to check

        Returns:
            True if value is a backend expression (pl.Expr, nw.Expr, ir.Expr, etc.)
        """
        # Check common expression type names
        type_name = type(value).__name__
        if type_name == "Expr":
            return True

        # Check module paths for known backends
        module = type(value).__module__
        if module and any(backend in module for backend in ("polars", "narwhals", "ibis")):
            return True

        return False

    def _detect_expression_backend(self, value: Any) -> str:
        """Detect what backend a native expression belongs to.

        Args:
            value: A native expression object

        Returns:
            The backend name as a string (e.g., 'polars', 'ibis', 'narwhals')
        """
        module = type(value).__module__

        if "polars" in module:
            return "polars"
        elif "ibis" in module:
            return "ibis"
        elif "narwhals" in module:
            return "narwhals"
        else:
            return type(value).__name__

    def visit(self, node: SubstraitNode) -> SupportedExpressions:
        """Visit a node and return the compiled backend expression.

        This is the main entry point. Uses double-dispatch via node.accept().
        Permitted native lowerings are reused within an unchanged input context.

        Args:
            node: Any SubstraitNode to compile

        Returns:
            Backend-native expression (pl.Expr, nw.Expr, ir.Expr, etc.)

        Raises:
            ValueError: If node type is unknown
        """
        scopes = self.type_context._scopes
        if not scopes:
            if self._input_data is not None:
                with self.input_scope(self._input_data):
                    return self.visit(node)
            return node.accept(self)
        if self.diagnostic_trace is not None or not self.reusable_lowering:
            return node.accept(self)

        scope = scopes[-1]
        if scope.lowered is None:
            scope.lowered = {}
        window = self._over_window_spec
        # Every backend-scoped lowering binding must be represented here.
        elements = getattr(self.backend, "_list_element_scope", ())
        # Resolved evidence is append-only. Capture its generation before
        # lowering: newly acquired metadata must invalidate an earlier result.
        key = (id(node), id(window), id(elements), len(scope.resolved))
        cached = scope.lowered.get(key)
        if cached is not None:
            return cached[3]
        result = node.accept(self)
        if self.reusable_lowering:
            scope.lowered[key] = (node, window, elements, result)
        return result

    def visit_literal(self, node: LiteralNode) -> SupportedExpressions:
        """Compile a literal value to backend expression.

        Args:
            node: LiteralNode with value and optional dtype

        Returns:
            Backend literal expression

        Raises:
            TypeError: If native expression doesn't match target backend
        """
        # Handle native expression passthrough (explicit dtype or auto-detected)
        if node.is_native or self._is_backend_expression(node.value):
            # Validate the native expression matches the target backend
            if not self.backend.is_native_expression(node.value):
                source_backend = self._detect_expression_backend(node.value)
                target_backend = self.backend.backend_type.value
                raise TypeError(
                    f"Backend mismatch: {source_backend} expression cannot be used " f"with {target_backend} backend"
                )
            fold_lowering(self, DEFERRED_ONLY)
            return node.value

        method = self.backend.lit
        fold_lowering(self, selected_lowering(method))
        return method(node.value, dtype=node.dtype)

    def visit_field_reference(self, node: FieldReferenceNode) -> SupportedExpressions:
        """Compile a column reference to backend expression.

        Args:
            node: FieldReferenceNode with column name

        Returns:
            Backend column expression
        """
        # Handle unknown_values for ternary logic (t_col semantics)
        # When unknown_values are specified, the column reference should
        # be wrapped to treat those values as UNKNOWN (0)
        if node.unknown_values is not None and len(node.unknown_values) > 0:
            # Build: when(col.is_in(unknown_values)).then(0).otherwise(col)
            # This is handled at compilation time, not at node creation
            # For now, just return the column - the ternary comparison
            # operators will handle the unknown_values
            pass

        method = self.backend.col
        fold_lowering(self, selected_lowering(method))
        return method(node.field)

    def _gate_enabled(self, function_key) -> bool:
        if not self.execution_context.policy.has_demand(PolicyConsumer.GATE):
            return False
        from mountainash.core.capabilities import CapabilityRegistry

        return CapabilityRegistry.has_policy_candidates(
            function_key, self.backend.backend_type, getattr(self.backend, "dialect", None),
            consumer=PolicyConsumer.GATE,
        )

    def _gate_and_resolve_args(
        self,
        function_key,
        arguments,
        protocol_method,
        *,
        method_name: str,
        gate_enabled: bool,
        compiled_arguments=None,
    ):
        """Apply optional gates, then resolve through an operation companion.

        Capability facts may still refuse an unsupported dynamic call.  They
        never decide how an accepted literal is lowered: that is the category
        companion's ordinary backend responsibility.
        """
        if gate_enabled:
            from mountainash.core.capabilities import (
                CapabilityLevel,
                CapabilityRegistry,
                Enforcement,
            )
            from mountainash.core.types import BackendCapabilityError

            backend_family = self.backend.backend_type
            dialect = getattr(self.backend, "dialect", None)
            sig_params = _protocol_sig_params(protocol_method)

            for i, arg in enumerate(arguments):
                param_name = _param_name_for(sig_params, i)
                fact = (
                    CapabilityRegistry.capability_for(
                        function_key, param_name, backend_family, dialect,
                        execution_context=self.execution_context,
                    )
                    if param_name is not None
                    else None
                )
                if fact is None or fact.enforcement is not Enforcement.GATE or fact.predicate is not None:
                    continue
                if fact.level is CapabilityLevel.UNSUPPORTED or (
                    fact.level is CapabilityLevel.LITERAL_ONLY
                    and isinstance(arg, ExpressionNode)
                    and not isinstance(arg, LiteralNode)
                ):
                    raise BackendCapabilityError(
                        fact.message,
                        backend=self.backend.BACKEND_NAME,
                        function_key=function_key,
                        limitation=fact,
                    )

        helper = self.backend.prepare_call_arguments
        fold_lowering(self, selected_lowering(helper))
        companion = getattr(self.backend, f"_prepare_call_{method_name}", None)
        if companion is not None:
            fold_lowering(self, selected_lowering(companion))
        prepared = helper(
            method_name, _CallOperandResolver, self,
            function_key, arguments, compiled_arguments,
        )
        if prepared is not None:
            return prepared
        resolved = []
        for index, argument in enumerate(arguments):
            if compiled_arguments is not None and index in compiled_arguments:
                value = compiled_arguments[index]
            elif isinstance(argument, ExpressionNode):
                value = self.visit(argument)
            else:
                value = argument
                if self._is_backend_expression(value):
                    fold_lowering(self, DEFERRED_ONLY)
            resolved.append(value)
        return resolved

    def _bound_call(
        self, function_key, protocol_method, arguments, options, *, gate_enabled: bool, window_spec=None,
    ):
        if not gate_enabled:
            return None
        from mountainash.core.capabilities.predicates import bind_expression_call

        bound = bind_expression_call(
            operation_key=function_key,
            backend=self.backend.backend_type,
            dialect=getattr(self.backend, "dialect", None),
            protocol_method=protocol_method,
            arguments=arguments,
            options=options,
        )
        if is_window_operation(function_key):
            effective_window = window_spec or self._over_window_spec
            keys = effective_window.order_by if effective_window is not None else ()
            bound = replace(bound, bindings={**bound.bindings, WINDOW_ROOT: {
                "order_keys": len(keys),
                "multi_key": len(keys) > 1,
                "partitioned": bool(effective_window is not None and effective_window.partition_by),
                "any_descending": any(sf.descending for sf in keys),
                "framed": effective_window is not None and (
                    effective_window.lower_bound is not None or effective_window.upper_bound is not None
                ),
                "rank_framed_mix": bool(self._rank_frame_mix),
                "nested_framed": self._frame_leaf_depth > 0,
            }})
        from mountainash.core.capabilities import CapabilityRegistry

        names = CapabilityRegistry.argument_form_names(bound, execution_context=self.execution_context)
        forms = {
            name: self.backend.native_argument_form(argument.value)
            for name in names
            if isinstance(argument := bound.bindings.get(name), LiteralNode) and argument.is_native
        }
        return replace(bound, native_argument_forms=forms) if forms else bound

    def _predicate_violations(self, bound, *, phase: str, operand_types=None) -> frozenset:
        """Blocking predicate facts for one bound call (empty without an active gate path)."""
        if bound is None:
            return frozenset()
        if operand_types is not None:
            bound = replace(bound, operand_types=operand_types)
        from mountainash.core.capabilities import CapabilityRegistry

        return CapabilityRegistry.violations_for(
            bound, phase=phase, execution_context=self.execution_context,
        )

    def _raise_violations(self, bound, violations) -> None:
        """Raise one typed refusal holding every blocking fact's message."""
        if not violations:
            return
        from mountainash.core.types import BackendCapabilityError

        ordered = sorted(violations, key=lambda f: (f.param, f.message))
        combined = "; ".join(f.message for f in ordered)
        raise BackendCapabilityError(
            combined,
            backend=self.backend.BACKEND_NAME,
            function_key=bound.operation_key,
            limitation=ordered[0],
            candidate_fact_keys=tuple(fact.fact_key for fact in ordered),
        )

    def _gate_predicate_violations(self, bound, *, phase: str, operand_types=None) -> None:
        """Collect blockers only when this operation has an active gate path."""
        self._raise_violations(
            bound, self._predicate_violations(bound, phase=phase, operand_types=operand_types)
        )

    def _gate_operation(self, function_key, *, gate_enabled: bool) -> None:
        if not gate_enabled:
            return
        from mountainash.core.capabilities import (
            CapabilityLevel, CapabilityRegistry, Enforcement, WILDCARD_PARAM,
        )
        from mountainash.core.types import BackendCapabilityError

        fact = CapabilityRegistry.capability_for(
            function_key, WILDCARD_PARAM, self.backend.backend_type,
            getattr(self.backend, "dialect", None),
            execution_context=self.execution_context,
        )
        if (
            fact is not None
            and fact.predicate is None
            and fact.enforcement is Enforcement.GATE
            and fact.level is CapabilityLevel.UNSUPPORTED
        ):
            raise BackendCapabilityError(
                fact.message, backend=self.backend.BACKEND_NAME,
                function_key=function_key, limitation=fact,
            )

    def _gate_options(self, function_key, options, *, gate_enabled: bool) -> None:
        if not gate_enabled or not options:
            return
        from mountainash.core.capabilities import CapabilityLevel, CapabilityRegistry, Enforcement
        from mountainash.core.types import BackendCapabilityError

        dialect = getattr(self.backend, "dialect", None)
        for name, value in options.items():
            fact = CapabilityRegistry.capability_for(
                function_key, name, self.backend.backend_type, dialect,
                option_value=str(value.value if isinstance(value, Enum) else value),
                execution_context=self.execution_context,
            )
            if (
                fact is not None
                and fact.predicate is None
                and fact.enforcement is Enforcement.GATE
                and (
                    fact.level is CapabilityLevel.UNSUPPORTED
                    or (fact.level is CapabilityLevel.LITERAL_ONLY and isinstance(value, ExpressionNode))
                )
            ):
                raise BackendCapabilityError(
                    fact.message, backend=self.backend.BACKEND_NAME,
                    function_key=function_key, limitation=fact,
                )

    def _required_operand_types(
        self, func_def, protocol_method, arguments, options=None, *, gate_enabled: bool,
    ) -> dict[str, Any]:
        """Resolve function-declared and capability metadata operands."""
        required = func_def.type_arguments
        direct_only: frozenset = frozenset()
        if gate_enabled:
            from mountainash.core.capabilities import CapabilityRegistry

            capability_names = CapabilityRegistry.metadata_operand_names(
                func_def.function_key,
                self.backend.backend_type,
                getattr(self.backend, "dialect", None),
                execution_context=self.execution_context,
            )
            if capability_names:
                # A capability predicate reads only a DIRECT operand (a column, a typed literal or a cast);
                # a computed operand is never inferred for it (item 441: computed expressions are not gated).
                direct_only = capability_names.difference(func_def.type_arguments)
                required = capability_names if not required else capability_names.union(required)
        if not required:
            return {}

        resolve = lambda name, argument: (  # noqa: E731
            self._direct_operand_type(argument) if name in direct_only else self.type_context.resolve(argument)
        )
        resolved: dict[str, Any] = {}
        for index, argument in enumerate(arguments):
            name = _param_name_for(_protocol_sig_params(protocol_method), index)
            if name is not None and name in required and isinstance(argument, ExpressionNode):
                resolved[name] = resolve(name, argument)
        if options:
            for name in required:
                argument = options.get(name)
                if name not in resolved and isinstance(argument, ExpressionNode):
                    resolved[name] = resolve(name, argument)
        missing = set(required).difference(resolved)
        if missing:
            raise self.type_context._unresolved(
                func_def.function_key,
                f"required operands are not bound: {', '.join(sorted(missing))}",
            )
        return resolved

    def _direct_operand_type(self, argument: ExpressionNode) -> Any:
        """Declared metadata of a direct operand; a computed or unresolvable operand is a neutral ``other``.

        Direct: a field reference (through an alias), a literal or a cast. Nothing is inferred for any other
        node, so a capability predicate on metadata never gates (or refuses) a computed expression.
        """
        from mountainash.core.dtypes.metadata import OperandType
        from mountainash.core.types import BackendCapabilityError
        from ..expression_system.function_keys.enums import FKEY_MOUNTAINASH_NAME
        from ..expression_nodes import CastNode, FieldReferenceNode, LiteralNode

        node = argument
        while (
            isinstance(node, ScalarFunctionNode)
            and isinstance(node.function_key, FKEY_MOUNTAINASH_NAME)
            and node.arguments
        ):
            node = node.arguments[0]
        if isinstance(node, (FieldReferenceNode, LiteralNode, CastNode)):
            try:
                return self.type_context.resolve(node)
            except BackendCapabilityError:
                pass
        return OperandType("other", "native", None)

    def visit_scalar_function(self, node: ScalarFunctionNode) -> SupportedExpressions:
        """Compile a scalar function call to backend expression.

        This is the main dispatch method that handles most operations.
        Uses FunctionRegistry to look up the protocol method and call it on the backend.

        Args:
            node: ScalarFunctionNode with function name, arguments, and options

        Returns:
            Backend expression result of calling the function
        """
        # Look up function definition from registry
        func_def = FunctionRegistry.get(node.function_key)

        # Get the protocol method from the function definition
        protocol_method = func_def.protocol_method
        if protocol_method is None:
            raise ValueError(f"Function {node.function_key} has no protocol_method defined")

        # Get method name from protocol method
        method_name = protocol_method.__name__

        gate_enabled = self._gate_enabled(node.function_key)
        bound = self._bound_call(
            node.function_key, protocol_method, node.arguments, node.options, gate_enabled=gate_enabled,
        )
        from mountainash.core.types import BackendCapabilityError

        raw = self._predicate_violations(bound, phase="raw")
        deferred = False
        if raw:
            from mountainash.core.capabilities import CapabilityRegistry

            # A call whose operand metadata can add a second reason reports both together: defer the
            # raw refusal until the metadata predicates have been evaluated (Decimal round with a refused mode).
            deferred = bool(CapabilityRegistry.metadata_operand_names(
                func_def.function_key, self.backend.backend_type, getattr(self.backend, "dialect", None),
                execution_context=self.execution_context,
            ))
            if not deferred:
                self._raise_violations(bound, raw)

        self._gate_operation(node.function_key, gate_enabled=gate_enabled)

        try:
            operand_types = self._required_operand_types(
                func_def, protocol_method, node.arguments, gate_enabled=gate_enabled,
            )
        except BackendCapabilityError:
            if deferred:
                # The declared raw refusal explains the call better than an unresolved operand.
                self._raise_violations(bound, raw)
            raise
        with self._frame_leaf_arguments(node.function_key):
            args = self._gate_and_resolve_args(
                node.function_key, node.arguments, protocol_method, method_name=method_name, gate_enabled=gate_enabled,
            )
        from ..expression_system.function_keys.enums import (
            FKEY_SUBSTRAIT_SCALAR_COMPARISON,
        )

        if node.function_key is FKEY_SUBSTRAIT_SCALAR_COMPARISON.COALESCE:
            helper = self.backend.prepare_coalesce_arguments
            fold_lowering(self, selected_lowering(helper))
            args = helper(
                args,
                [self.type_context.is_null_scalar(argument) for argument in node.arguments],
                self.type_context.cached_native(node),
            )
        self._raise_violations(
            bound, raw | self._predicate_violations(bound, phase="complete", operand_types=operand_types),
        )

        # Get the backend method
        if not hasattr(self.backend, method_name):
            raise AttributeError(
                f"Backend {type(self.backend).__name__} has no method '{method_name}' "
                f"for function {node.function_key}"
            )
        method = getattr(self.backend, method_name)
        fold_lowering(self, selected_lowering(method, func_def.lowering))

        options = node.options or {}
        self._gate_options(node.function_key, options, gate_enabled=gate_enabled)
        diagnostic = None
        if self.diagnostic_trace is not None:
            diagnostic = self.diagnostic_trace.record(
                node,
                backend_family=self.backend.backend_type,
                dialect=getattr(self.backend, "dialect", None),
                conform_node_id=self.conform_node_id,
            )
        try:
            with self.backend.operand_types(operand_types):
                result = method(*args, **options) if options else method(*args)
            return self._frame_leaf(node.function_key, result)
        except Exception:
            self.raising_diagnostic = diagnostic
            raise

    def visit_if_then(self, node: IfThenNode) -> SupportedExpressions:
        """Compile a conditional expression to backend expression.

        Handles when/then/otherwise chains. This is used for:
        - Direct when().then().otherwise() expressions
        - Ternary logic lowering (t_eq, t_gt, etc.)

        Args:
            node: IfThenNode with conditions list and else_clause

        Returns:
            Backend conditional expression
        """
        if not node.conditions:
            return self.visit(node.else_clause)

        from ..expression_system.function_keys.enums import FKEY_SUBSTRAIT_CONDITIONAL

        function_key = FKEY_SUBSTRAIT_CONDITIONAL.IF_THEN_ELSE
        func_def = FunctionRegistry.get(function_key)
        protocol_method = func_def.protocol_method
        gate_enabled = self._gate_enabled(function_key)
        needs_binding = gate_enabled or bool(func_def.type_arguments)
        result_type, requires_null_carrier = self._conditional_result_metadata(node)
        logical_else = node.else_clause
        last_index = len(node.conditions) - 1
        compiled_arguments: dict[int, SupportedExpressions] | None = None
        for index in range(last_index, -1, -1):
            condition, branch = node.conditions[index]
            arguments = (condition, branch, logical_else)
            operand_types = {}
            if gate_enabled:
                bound = self._bound_call(
                    function_key, protocol_method, arguments, None, gate_enabled=gate_enabled,
                )
                self._gate_predicate_violations(bound, phase="raw")
                self._gate_operation(function_key, gate_enabled=gate_enabled)
            if needs_binding:
                operand_types = self._required_operand_types(
                    func_def, protocol_method, arguments, gate_enabled=gate_enabled,
                )
            args = self._gate_and_resolve_args(
                function_key,
                arguments,
                protocol_method,
                method_name="if_then_else",
                gate_enabled=gate_enabled,
                compiled_arguments=compiled_arguments,
            )
            if gate_enabled:
                self._gate_predicate_violations(bound, phase="complete", operand_types=operand_types)
            args[1] = self._normalize_conditional_branch(
                branch, args[1], result_type, requires_null_carrier
            )
            if index == last_index:
                args[2] = self._normalize_conditional_branch(
                    node.else_clause, args[2], result_type, requires_null_carrier
                )
            method = self.backend.if_then_else
            fold_lowering(self, selected_lowering(method, func_def.lowering))
            with self.backend.operand_types(operand_types):
                current = self.backend.if_then_else(*args)
            if index:
                compiled_arguments = {2: current}
                logical_else = (
                    IfThenNode(conditions=[(condition, branch)], else_clause=logical_else)
                    if needs_binding else current
                )
        return self._normalize_if_then_result(current, result_type, requires_null_carrier)

    def _conditional_result_metadata(self, node: IfThenNode) -> tuple[Any, bool]:
        """Use declared metadata only for an uncached null-carrier conditional."""
        branches = [result for _, result in node.conditions] + [node.else_clause]
        result_type = self.type_context.cached_native(node)
        if result_type is None:
            if not self.type_context.active or not any(
                self.type_context.is_null_scalar(branch) for branch in branches
            ):
                return None, False
            result_type = self.type_context.resolve_declared_native(node)
            if result_type is None:
                return None, False
        branch_types = [self.type_context.cached_native(branch) for branch in branches]
        has_literal_null = any(
            branch_type is not None
            and branch_type.descriptor.logical_kind == "null"
            for branch_type in branch_types
        )
        storages = {
            branch_type.descriptor.storage_kind
            for branch_type in branch_types
            if branch_type is not None
        }
        has_nullable_storage = bool(
            {"pandas_nullable", "pandas_arrow"}.intersection(storages)
        )
        concrete = [
            branch_type
            for branch_type in branch_types
            if branch_type is not None
            and branch_type.descriptor.logical_kind != "null"
        ]
        different_dtypes = bool(concrete) and any(
            branch_type.native_dtype != concrete[0].native_dtype
            for branch_type in concrete[1:]
        )
        requires_null_carrier = (
            has_literal_null
            or different_dtypes
            or (has_nullable_storage and len(storages) > 1)
        )
        return result_type, requires_null_carrier

    def _normalize_conditional_branch(
        self,
        node: ExpressionNode,
        expression: SupportedExpressions,
        result_type: Any,
        requires_null_carrier: bool,
    ) -> SupportedExpressions:
        """Prepare a concrete branch only when its result type is already known."""
        if result_type is None:
            return expression
        branch_type = self.type_context.cached_native(node)
        if branch_type is None:
            return expression
        helper = self.backend.normalize_conditional_branch
        fold_lowering(self, selected_lowering(helper))
        return helper(
            expression,
            branch_type,
            result_type,
            requires_null_carrier=requires_null_carrier,
        )

    def _normalize_if_then_result(
        self,
        expression: SupportedExpressions,
        result_type: Any,
        requires_null_carrier: bool,
    ) -> SupportedExpressions:
        """Apply the declared backend storage contract without resolving anew."""
        if result_type is None or not requires_null_carrier:
            return expression
        helper = self.backend.normalize_conditional_result
        fold_lowering(self, selected_lowering(helper))
        return helper(
            expression,
            result_type,
            requires_null_carrier=requires_null_carrier,
        )

    def visit_cast(self, node: CastNode) -> SupportedExpressions:
        """Compile a type cast to backend expression.

        Args:
            node: CastNode with input expression and target type

        Returns:
            Backend cast expression
        """
        from ..expression_system.function_keys.enums import FKEY_SUBSTRAIT_CAST

        function_key = FKEY_SUBSTRAIT_CAST.CAST
        func_def = FunctionRegistry.get(function_key)
        protocol_method = func_def.protocol_method
        arguments = (node.input,)
        options = {"dtype": node.target_type, "failure_behavior": node.failure_behavior}
        gate_enabled = self._gate_enabled(function_key)
        bound = self._bound_call(
            function_key, protocol_method, arguments, options, gate_enabled=gate_enabled,
        )
        self._gate_predicate_violations(bound, phase="raw")
        self._gate_operation(function_key, gate_enabled=gate_enabled)
        from mountainash.core.dtypes import (
            MountainashDtype, dtype_is_complete, registry, resolve_dtype_parameters,
        )
        from mountainash.core.dtypes.canonical import PARAMETERIZED_DTYPES

        target = node.target_type
        if getattr(self.backend, "dialect", None) == "narwhals-pandas" and (
            target is MountainashDtype.TIMESTAMP
            or target is MountainashDtype.DURATION
            or (
                isinstance(target, PARAMETERIZED_DTYPES)
                and target.native is None and not dtype_is_complete(target)
            )
        ):
            # Eager pandas declarations are available without lazy schema probing.
            source = self.type_context.resolve_declared_native(node.input)
            if source is not None and source.native_dtype is not None:
                options["dtype"] = resolve_dtype_parameters(
                    target, registry.from_native(source.native_dtype),
                )
        operand_types = self._required_operand_types(
            func_def, protocol_method, arguments, gate_enabled=gate_enabled,
        )
        if getattr(self.backend, "dialect", None) == "narwhals-pyarrow" and self.type_context.active:
            from mountainash.core.types import BackendCapabilityError
            # Arrow's cast kernels reject float->integer truncation and
            # string->time; the cast lowering rewrites those in Narwhals from
            # the bound source operand.
            try:
                operand_types = {**operand_types, "x": self.type_context.resolve(node.input)}
            except BackendCapabilityError:
                pass
        args = self._gate_and_resolve_args(
            function_key, arguments, protocol_method, method_name="cast", gate_enabled=gate_enabled,
        )
        self._gate_predicate_violations(bound, phase="complete", operand_types=operand_types)
        self._gate_options(function_key, options, gate_enabled=gate_enabled)
        method = getattr(self.backend, "cast")
        fold_lowering(self, selected_lowering(method, func_def.lowering))
        with self.backend.operand_types(operand_types):
            return method(*args, **options)

    def visit_singular_or_list(self, node: SingularOrListNode) -> SupportedExpressions:
        """Compile a membership test (IN operator) to backend expression."""
        from mountainash.expressions.core.expression_system.function_keys.enums import (
            FKEY_MOUNTAINASH_SCALAR_SET,
        )
        from mountainash.expressions.core.expression_system.function_mapping.registry import (
            ExpressionFunctionRegistry,
        )

        protocol_method = ExpressionFunctionRegistry.get_protocol_method(FKEY_MOUNTAINASH_SCALAR_SET.IS_IN)
        gate_enabled = self._gate_enabled(FKEY_MOUNTAINASH_SCALAR_SET.IS_IN)
        # needle maps to param 0; every options member maps to *haystack
        # (VAR_POSITIONAL) via _param_name_for's trailing-varargs rule.
        value_expr, *options = self._gate_and_resolve_args(
            FKEY_MOUNTAINASH_SCALAR_SET.IS_IN,
            (node.value, *node.options),
            protocol_method,
            method_name="is_in",
            gate_enabled=gate_enabled,
        )
        func_def = ExpressionFunctionRegistry.get(FKEY_MOUNTAINASH_SCALAR_SET.IS_IN)
        method = getattr(self.backend, "is_in")
        fold_lowering(self, selected_lowering(method, func_def.lowering))
        return method(value_expr, *options)

    def visit_window_function(self, node: WindowFunctionNode) -> SupportedExpressions:
        """Compile a window function node to backend expression.

        Resolves the function from the registry, calls the backend method,
        then applies the window specification.

        Args:
            node: WindowFunctionNode with function_key, arguments, and window_spec.

        Returns:
            Backend expression with window context applied.

        Raises:
            ValueError: If neither this node nor an enclosing .over() supplies a window.
        """
        window_spec = node.window_spec or self._over_window_spec
        if window_spec is None:
            raise ValueError(
                f"Window function '{node.function_key.value}' requires .over() — "
                f"e.g., col('x').{node.function_key.name.lower()}().over('group')"
            )

        # Look up function definition from registry
        func_def = FunctionRegistry.get(node.function_key)
        protocol_method = func_def.protocol_method
        if protocol_method is None:
            raise ValueError(f"Window function {node.function_key} has no protocol_method defined")
        method_name = protocol_method.__name__

        options = dict(node.options) if node.options else {}
        protocol_params = _protocol_sig_params(protocol_method)
        takes_order_by = any(p.name == "order_by" for p in protocol_params)
        takes_partition_by = any(p.name == "partition_by" for p in protocol_params)
        rank_family = is_rank_family_operation(node.function_key)
        if rank_family:
            self._rank_family_seen = True

        gate_enabled = self._gate_enabled(node.function_key)
        bound = self._bound_call(
            node.function_key, protocol_method, node.arguments, options, window_spec=window_spec,
            gate_enabled=gate_enabled,
        )
        self._gate_predicate_violations(bound, phase="raw")
        self._gate_operation(node.function_key, gate_enabled=gate_enabled)
        operand_types = self._required_operand_types(
            func_def, protocol_method, node.arguments, options, gate_enabled=gate_enabled,
        )
        with self._frame_leaf_arguments(node.function_key, window_spec):
            compiled_args = self._gate_and_resolve_args(
                node.function_key, node.arguments, protocol_method, method_name=method_name, gate_enabled=gate_enabled,
            )
        self._gate_predicate_violations(bound, phase="complete", operand_types=operand_types)
        self._gate_options(node.function_key, options, gate_enabled=gate_enabled)

        # Ranking functions receive every sort key with its direction (backlog 364).
        # Keys are native expressions, so they bypass option gating.
        call_kwargs = dict(options)
        if takes_order_by:
            call_kwargs["order_by"] = tuple(
                (self.visit(FieldReferenceNode(field=sf.column)), sf.descending)
                for sf in window_spec.order_by
            )
        if takes_partition_by:
            call_kwargs["partition_by"] = tuple(self._resolve_partition_by(window_spec))

        method = getattr(self.backend, method_name)
        with self.backend.operand_types(operand_types):
            result = method(*compiled_args, **call_kwargs) if call_kwargs else method(*compiled_args)
        fold_lowering(self, selected_lowering(method, func_def.lowering))
        result = self._frame_leaf(node.function_key, result, window_spec)
        # An enclosing OverNode applies its window to the composed expression.
        # Applying it here too would create a nested native window.
        if node.window_spec is None:
            return result
        return self._apply_window_spec(result, window_spec, nulls_last=rank_family)

    def visit_over(self, node: OverNode) -> SupportedExpressions:
        """Compile an OverNode — wraps any expression with window context.

        Visits the inner expression first, then applies the window specification.

        Args:
            node: OverNode with expression and window_spec.

        Returns:
            Backend expression with window context applied.
        """
        previous = (self._over_window_spec, self._rank_family_seen, self._rank_frame_mix)
        self._over_window_spec, self._rank_family_seen = node.window_spec, False
        self._rank_frame_mix = self._rank_framed_mix(node.expression, node.window_spec)
        try:
            inner_result = self.visit(node.expression)
            nulls_last = self._rank_family_seen
        finally:
            self._over_window_spec, self._rank_family_seen, self._rank_frame_mix = previous
        return self._apply_window_spec(inner_result, node.window_spec, nulls_last=nulls_last)

    @staticmethod
    def _descendant_function_keys(node: Any) -> list[Any]:
        keys: list[Any] = []

        def walk(value: Any) -> None:
            if isinstance(value, ExpressionNode):
                if getattr(value, "function_key", None) is not None:
                    keys.append(value.function_key)
                for name in type(value).model_fields:
                    walk(getattr(value, name))
            elif isinstance(value, (list, tuple)):
                for item in value:
                    walk(item)

        walk(node)
        return keys

    def _rank_framed_mix(self, expression: Any, window_spec: Any) -> bool:
        """A framed window whose expression holds both a rank function and a frame-sensitive one."""
        if window_spec.lower_bound is None and window_spec.upper_bound is None:
            return False
        keys = self._descendant_function_keys(expression)
        return any(map(is_rank_family_operation, keys)) and any(map(is_frame_sensitive_operation, keys))

    @contextmanager
    def _frame_leaf_arguments(self, function_key: Any, window_spec: Any = None) -> Iterator[None]:
        """Mark the arguments of a frame-sensitive call under a row frame as nested.

        A frame-sensitive call compiled inside them binds ``__window__.nested_framed``, and sees the window
        as its context when the call carries its own window spec.
        """
        spec = window_spec or self._over_window_spec
        framed = spec is not None and (spec.lower_bound is not None or spec.upper_bound is not None)
        if not (framed and is_frame_sensitive_operation(function_key)):
            yield
            return
        # A call with its own window spec (first_value().over(...)) has no enclosing OverNode, so its arguments
        # would fail the missing-context check before the nested-call refusal could see them.
        previous = self._over_window_spec
        if previous is None:
            self._over_window_spec = spec
        self._frame_leaf_depth += 1
        try:
            yield
        finally:
            self._frame_leaf_depth -= 1
            self._over_window_spec = previous

    def _frame_leaf(self, function_key: Any, expression: Any, window_spec: Any = None) -> Any:
        """Let a backend that frames each call (Polars) apply the row frame to one frame-sensitive call.

        The window's partitioning and ordering are still applied to the finished expression by ``apply_window``.
        """
        spec = window_spec or self._over_window_spec
        if not (
            self.backend.lowers_row_frames_at_leaf
            and spec is not None
            and (spec.lower_bound is not None or spec.upper_bound is not None)
            and is_frame_sensitive_operation(function_key)
        ):
            return expression
        method = self.backend.apply_row_frame
        fold_lowering(self, selected_lowering(method))
        return method(
            expression,
            lower_bound=spec.lower_bound,
            upper_bound=spec.upper_bound,
            empty_frame_null=frame_empty_is_null(function_key),
        )

    def _resolve_partition_by(self, window_spec: Any) -> list[Any]:
        partition_by: list[Any] = []
        for p in window_spec.partition_by:
            if isinstance(p, ExpressionNode):
                partition_by.append(self.visit(p))
            elif isinstance(p, str):
                partition_by.append(self.visit(FieldReferenceNode(field=p)))
            else:
                partition_by.append(p)
                if self._is_backend_expression(p):
                    fold_lowering(self, DEFERRED_ONLY)
        return partition_by

    def _apply_window_spec(self, expr: Any, window_spec: Any, *, nulls_last: bool = False) -> SupportedExpressions:
        """Apply a WindowSpec to a native backend expression.

        Resolves partition_by and order_by columns, then delegates to
        the backend's apply_window method.

        Args:
            expr: Native backend expression to apply window context to.
            window_spec: WindowSpec with partition_by, order_by, and bounds.
            nulls_last: The windowed expression contains a rank-family function (null sort keys are unranked).

        Returns:
            Backend expression with window context applied.
        """
        partition_by = self._resolve_partition_by(window_spec)

        # Resolve order_by expressions
        order_by = []
        for sf in window_spec.order_by:
            col_expr = self.visit(FieldReferenceNode(field=sf.column))
            order_by.append((col_expr, sf.descending))

        method = self.backend.apply_window
        fold_lowering(self, selected_lowering(method))
        return method(
            expr,
            partition_by=partition_by,
            order_by=order_by,
            lower_bound=window_spec.lower_bound,
            upper_bound=window_spec.upper_bound,
            nulls_last=nulls_last,
            order_nulls_last=tuple(sf.nulls_last for sf in window_spec.order_by),
        )
