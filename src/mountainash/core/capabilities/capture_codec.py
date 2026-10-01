"""Closed, lossless JSON codec for immutable native capability evidence."""

from __future__ import annotations

import builtins
import hashlib
import json
import math
from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
from functools import lru_cache
from typing import Any
from mountainash.core.capabilities.capture import CapturedAddress
from mountainash.core.capabilities.schema import CaptureValue, _canonical_enum_capture, _canonical_enum_reference

_SCHEMA_VERSION = 1
_MAX_BYTES = 32 * 1024 * 1024
_MAX_DEPTH = 128


class CaptureCodecError(ValueError):
    """Invalid or unsupported capture data; original bytes are retained on decode errors."""

    def __init__(self, message: str, *, original_bytes: bytes | None = None) -> None:
        super().__init__(message)
        self.original_bytes = original_bytes


class UnsupportedCaptureAuthority(CaptureCodecError):
    """A wire authority is not present in the closed local decode authority."""


@dataclass(frozen=True)
class DecodedCapture:
    authority: CapturedAddress
    value: object


@lru_cache(maxsize=1)
def _native_types() -> dict[str, type]:
    from mountainash.core.capabilities.applicability import Applicability, CoordinateConstraint, Region
    from mountainash.core.capabilities.capture import (
        CapturedAssertion,
        Environment,
        EnvironmentCoordinate,
        SourceOrigin,
        UnresolvedHistoricalValue,
    )
    from mountainash.core.capabilities.declarations import (
        BoundSegment,
        CapabilityInformation,
        CapabilityKey,
        CapabilityPolicyRule,
        CapabilitySegment,
        QualifiedCapabilityKey,
        QualifiedInformation,
        QualifiedInformationKey,
        QualifiedPolicy,
        Selector,
    )
    from mountainash.core.capabilities.gaps import GapInventory, GapKey, InventoryGap, InventoryWide
    from mountainash.core.capabilities.identity import BackendIdentity, Dialect, FamilyWide, Scope
    from mountainash.core.capabilities.observations import (
        DeclarationAssessment,
        ObservationCapture,
        PointObservation,
    )
    from mountainash.core.capabilities.retired import AssertionChange, HistoricalBoundary
    from mountainash.core.capabilities.schema import (
        CallableRef,
        CapabilityFact,
        Clause,
        CompositionTarget,
        EntrypointStageTarget,
        ExternalCallableRef,
        ExternalEntrypointTarget,
        KnownGap,
        OperationTarget,
        Predicate,
        ProtocolMethodTarget,
    )

    classes = (
        CapturedAddress,
        UnresolvedHistoricalValue,
        CapturedAssertion,
        EnvironmentCoordinate,
        Environment,
        SourceOrigin,
        BackendIdentity,
        FamilyWide,
        Dialect,
        Scope,
        CoordinateConstraint,
        Region,
        Applicability,
        Selector,
        CapabilityKey,
        QualifiedCapabilityKey,
        QualifiedInformationKey,
        CapabilityInformation,
        QualifiedInformation,
        CapabilityPolicyRule,
        QualifiedPolicy,
        CapabilitySegment,
        BoundSegment,
        CaptureValue,
        CallableRef,
        OperationTarget,
        CompositionTarget,
        ProtocolMethodTarget,
        EntrypointStageTarget,
        ExternalCallableRef,
        ExternalEntrypointTarget,
        CapabilityFact,
        Clause,
        Predicate,
        KnownGap,
        InventoryWide,
        GapKey,
        InventoryGap,
        GapInventory,
        HistoricalBoundary,
        AssertionChange,
        PointObservation,
        DeclarationAssessment,
        ObservationCapture,
    )
    return {f"{cls.__module__}.{cls.__qualname__}": cls for cls in classes}


def _exception_authorities(exception_types: tuple[type[Exception], ...]) -> dict[str, type[Exception]]:
    authorities = {
        f"builtins.{name}": value
        for name, value in vars(builtins).items()
        if isinstance(value, type) and issubclass(value, Exception)
    }
    if type(exception_types) is not tuple:
        raise TypeError("exception_types must be an immutable tuple")
    for value in exception_types:
        if not isinstance(value, type) or not issubclass(value, Exception):
            raise TypeError("exception_types must contain exception classes")
        authorities[f"{value.__module__}.{value.__qualname__}"] = value
    return authorities


def _canonical(node: object) -> str:
    return json.dumps(node, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _encode(value: object, blobs: dict[str, bytes], depth: int = 0) -> dict[str, Any]:
    if depth > _MAX_DEPTH:
        raise CaptureCodecError("capture exceeds maximum nesting depth")
    if value is None:
        return {"tag": "null"}
    if type(value) is bool:
        return {"tag": "bool", "value": value}
    if type(value) is int:
        return {"tag": "integer", "value": str(value)}
    if type(value) is float:
        return {"tag": "float", "value": value.hex() if math.isfinite(value) else ("nan" if math.isnan(value) else "+inf" if value > 0 else "-inf")}
    if type(value) is str:
        return {"tag": "text", "value": value}
    if type(value) is bytes:
        digest = hashlib.sha256(value).hexdigest()
        previous = blobs.setdefault(digest, value)
        if previous != value:
            raise CaptureCodecError("SHA-256 collision in retained capture blobs")
        return {"tag": "bytes", "digest": digest}
    if isinstance(value, Enum):
        try:
            module, authority, member = _canonical_enum_reference(value)
        except (TypeError, ValueError) as exc:
            raise UnsupportedCaptureAuthority(f"unsupported enum authority {type(value).__module__}.{type(value).__qualname__}") from exc
        return {"tag": "enum", "module": module, "authority": authority, "member": member}
    if isinstance(value, type) and issubclass(value, Exception):
        return {"tag": "exception", "authority": f"{value.__module__}.{value.__qualname__}"}
    if type(value) is tuple:
        return {"tag": "tuple", "items": [_encode(item, blobs, depth + 1) for item in value]}
    if type(value) is frozenset:
        items = [_encode(item, blobs, depth + 1) for item in value]
        items.sort(key=_canonical)
        return {"tag": "frozenset", "items": items}
    native = _native_types()
    name = f"{type(value).__module__}.{type(value).__qualname__}"
    if native.get(name) is not type(value) and type(value) is not CaptureValue:
        raise UnsupportedCaptureAuthority(f"unsupported native capture type {name}")
    if not is_dataclass(value) or isinstance(value, type):
        raise CaptureCodecError(f"unsupported native capture value {type(value).__name__}")
    record_fields = {
        field.name: _encode(getattr(value, field.name), blobs, depth + 1)
        for field in fields(value)
        if field.init
    }
    return {"tag": "native", "type": name, "fields": record_fields}


def _require_object(value: object, keys: set[str], what: str) -> dict[str, Any]:
    if type(value) is not dict or set(value) != keys:
        raise CaptureCodecError(f"invalid {what} fields")
    return value


def _decode(
    node: object,
    blobs: dict[str, bytes],
    used_blobs: set[str],
    exception_authorities: dict[str, type[Exception]],
    depth: int = 0,
) -> object:
    if depth > _MAX_DEPTH:
        raise CaptureCodecError("capture exceeds maximum nesting depth")
    if type(node) is not dict or type(node.get("tag")) is not str:
        raise CaptureCodecError("capture node must be a tagged object")
    tag = node["tag"]
    if tag == "null":
        _require_object(node, {"tag"}, "null")
        return None
    if tag == "bool":
        item = _require_object(node, {"tag", "value"}, "boolean")
        if type(item["value"]) is not bool:
            raise CaptureCodecError("invalid boolean payload")
        return item["value"]
    if tag == "integer":
        item = _require_object(node, {"tag", "value"}, "integer")
        if type(item["value"]) is not str:
            raise CaptureCodecError("invalid integer payload")
        try:
            result = int(item["value"])
        except ValueError as exc:
            raise CaptureCodecError("invalid integer payload") from exc
        if str(result) != item["value"]:
            raise CaptureCodecError("noncanonical integer payload")
        return result
    if tag == "float":
        item = _require_object(node, {"tag", "value"}, "float")
        if type(item["value"]) is not str:
            raise CaptureCodecError("invalid float payload")
        try:
            value = float.fromhex(item["value"]) if item["value"] not in {"nan", "+inf", "-inf"} else {"nan": float("nan"), "+inf": float("inf"), "-inf": float("-inf")}[item["value"]]
        except (ValueError, KeyError) as exc:
            raise CaptureCodecError("invalid float payload") from exc
        if item["value"] not in {"nan", "+inf", "-inf"} and value.hex() != item["value"]:
            raise CaptureCodecError("noncanonical float payload")
        return value
    if tag == "text":
        item = _require_object(node, {"tag", "value"}, "text")
        if type(item["value"]) is not str:
            raise CaptureCodecError("invalid text payload")
        return item["value"]
    if tag == "bytes":
        item = _require_object(node, {"tag", "digest"}, "bytes")
        digest = item["digest"]
        if type(digest) is not str or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise CaptureCodecError("invalid bytes digest")
        if digest not in blobs:
            raise CaptureCodecError("missing retained capture blob")
        used_blobs.add(digest)
        return blobs[digest]
    if tag == "tuple" or tag == "frozenset":
        item = _require_object(node, {"tag", "items"}, tag)
        if type(item["items"]) is not list:
            raise CaptureCodecError(f"invalid {tag} payload")
        decoded = tuple(_decode(child, blobs, used_blobs, exception_authorities, depth + 1) for child in item["items"])
        if tag == "tuple":
            return decoded
        if len(set(decoded)) != len(decoded):
            raise CaptureCodecError("duplicate frozenset members")
        return frozenset(decoded)
    if tag == "enum":
        item = _require_object(node, {"tag", "module", "authority", "member"}, "enum")
        if any(type(item[name]) is not str or not item[name] for name in ("module", "authority", "member")):
            raise CaptureCodecError("invalid enum payload")
        try:
            module, authority, member = _canonical_enum_capture((item["module"], item["authority"], item["member"]))
            from mountainash.core.capabilities.schema import _enum_authorities

            return _enum_authorities()[(module, authority)].__members__[member]
        except (TypeError, ValueError, KeyError) as exc:
            raise UnsupportedCaptureAuthority("unsupported enum authority or member") from exc
    if tag == "exception":
        item = _require_object(node, {"tag", "authority"}, "exception")
        name = item["authority"]
        if type(name) is not str or name not in exception_authorities:
            raise UnsupportedCaptureAuthority(f"unsupported exception authority {name!r}")
        return exception_authorities[name]
    if tag == "native":
        item = _require_object(node, {"tag", "type", "fields"}, "native value")
        name = item["type"]
        native = _native_types()
        cls = native.get(name) if type(name) is str else None
        if cls is None and name != f"{CaptureValue.__module__}.{CaptureValue.__qualname__}":
            raise UnsupportedCaptureAuthority(f"unsupported native capture type {name!r}")
        if type(item["fields"]) is not dict:
            raise CaptureCodecError("native fields must be an object")
        expected = {field.name for field in fields(cls) if field.init} if cls is not None else {"tag", "value"}
        if set(item["fields"]) != expected:
            raise CaptureCodecError(f"invalid fields for native capture type {name}")
        decoded_fields = {
            key: _decode(value, blobs, used_blobs, exception_authorities, depth + 1)
            for key, value in item["fields"].items()
        }
        try:
            return cls(**decoded_fields) if cls is not None else CaptureValue(**decoded_fields)
        except (TypeError, ValueError, KeyError) as exc:
            raise CaptureCodecError(f"invalid payload for native capture type {name}") from exc
    raise CaptureCodecError(f"unknown capture tag {tag!r}")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise CaptureCodecError(f"duplicate JSON field {key!r}")
        result[key] = value
    return result


def _check_depth(data: bytes) -> None:
    depth = 0
    in_string = False
    escaped = False
    for byte in data:
        if in_string:
            if escaped:
                escaped = False
            elif byte == 0x5C:
                escaped = True
            elif byte == 0x22:
                in_string = False
        elif byte == 0x22:
            in_string = True
        elif byte in (0x5B, 0x7B):
            depth += 1
            if depth > _MAX_DEPTH:
                raise CaptureCodecError("capture exceeds maximum nesting depth")
        elif byte in (0x5D, 0x7D):
            depth -= 1


def encode_capture(value: object, *, authority: CapturedAddress) -> bytes:
    """Encode supported immutable capability evidence as deterministic UTF-8 JSON."""
    if type(authority) is not CapturedAddress:
        raise TypeError("capture authority requires CapturedAddress")
    blobs: dict[str, bytes] = {}
    payload = _encode(value, blobs)
    encoded_authority = _encode(authority, blobs)
    envelope = {
        "schema_version": _SCHEMA_VERSION,
        "authority": encoded_authority,
        "payload": payload,
        "blobs": {digest: content.hex() for digest, content in sorted(blobs.items())},
    }
    data = _canonical(envelope).encode("utf-8")
    if len(data) > _MAX_BYTES:
        raise CaptureCodecError("capture exceeds maximum encoded byte size")
    _check_depth(data)
    return data


def decode_capture(data: bytes, *, exception_types: tuple[type[Exception], ...] = ()) -> DecodedCapture:
    """Decode a closed native capture; failures retain the original wire bytes."""
    original_bytes = data if type(data) is bytes else None
    try:
        if type(data) is not bytes:
            raise CaptureCodecError("capture input must be immutable bytes")
        if len(data) > _MAX_BYTES:
            raise CaptureCodecError("capture exceeds maximum input byte size")
        _check_depth(data)
        try:
            envelope = json.loads(data.decode("utf-8"), object_pairs_hook=_reject_duplicate_keys, parse_constant=lambda value: (_ for _ in ()).throw(CaptureCodecError(f"invalid JSON constant {value}")))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CaptureCodecError("capture is not valid UTF-8 JSON") from exc
        if type(envelope) is not dict or set(envelope) != {"schema_version", "authority", "payload", "blobs"}:
            raise CaptureCodecError("invalid capture envelope fields")
        version = envelope["schema_version"]
        if type(version) is not int or version != _SCHEMA_VERSION:
            raise CaptureCodecError(f"unsupported capture schema version {version!r}")
        raw_blobs = envelope["blobs"]
        if type(raw_blobs) is not dict:
            raise CaptureCodecError("capture blobs must be an object")
        blobs: dict[str, bytes] = {}
        for digest, content in raw_blobs.items():
            if type(digest) is not str or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise CaptureCodecError("invalid blob digest")
            if type(content) is not str:
                raise CaptureCodecError("blob contents must be lowercase hexadecimal text")
            try:
                decoded = bytes.fromhex(content)
            except ValueError as exc:
                raise CaptureCodecError("invalid hexadecimal blob contents") from exc
            if decoded.hex() != content or hashlib.sha256(decoded).hexdigest() != digest:
                raise CaptureCodecError("blob digest does not match retained bytes")
            blobs[digest] = decoded
        exception_authorities = _exception_authorities(exception_types)
        used_blobs: set[str] = set()
        authority = _decode(envelope["authority"], blobs, used_blobs, exception_authorities)
        if type(authority) is not CapturedAddress:
            raise CaptureCodecError("capture producer authority must decode to CapturedAddress")
        value = _decode(envelope["payload"], blobs, used_blobs, exception_authorities)
        if used_blobs != set(blobs):
            raise CaptureCodecError("capture contains unreferenced retained blobs")
        return DecodedCapture(authority, value)
    except UnsupportedCaptureAuthority as exc:
        exc.original_bytes = original_bytes
        raise
    except CaptureCodecError as exc:
        exc.original_bytes = original_bytes
        raise
    except (TypeError, ValueError, KeyError, RecursionError) as exc:
        raise CaptureCodecError("invalid native capability capture", original_bytes=original_bytes) from exc
