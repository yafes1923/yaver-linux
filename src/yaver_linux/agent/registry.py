"""Unified typed capability registry and discovery service."""
from __future__ import annotations

from threading import RLock
from typing import Any

from ..plain_turkish import CAPABILITY_TITLES_TR
from .contracts import CapabilitySpec, RiskLevel, SchemaValidationError, validate_schema


class CapabilityRegistry:
    """Thread-safe typed registry shared by built-in, desktop, file, system, interaction, MCP, and browser tools."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._specs: dict[str, CapabilitySpec] = {}
        self._ordered: tuple[CapabilitySpec, ...] | None = None

    def register(self, spec: CapabilitySpec, *, replace: bool = False) -> None:
        if not isinstance(spec, CapabilitySpec):
            raise TypeError("CapabilitySpec bekleniyor.")
        if not spec.name or len(spec.name) > 120:
            raise ValueError("Geçersiz yetenek adı.")
        with self._lock:
            if spec.name in self._specs and not replace:
                raise ValueError(f"Yetenek zaten kayıtlı: {spec.name}")
            self._specs[spec.name] = spec
            # A bracketed detail is for the model; lists on screen show the plain name.
            CAPABILITY_TITLES_TR[spec.name] = spec.title_tr.split(" (", 1)[0] or spec.title_tr
            self._ordered = None

    def unregister(self, name: str) -> bool:
        with self._lock:
            removed = self._specs.pop(name, None) is not None
            if removed:
                self._ordered = None
            return removed

    def unregister_by_source(self, source: str) -> int:
        with self._lock:
            keys = [k for k, v in self._specs.items() if v.source == source]
            for k in keys:
                del self._specs[k]
            if keys:
                self._ordered = None
            return len(keys)

    def get(self, name: str) -> CapabilitySpec | None:
        with self._lock:
            return self._specs.get(name)

    def require(self, name: str) -> CapabilitySpec:
        spec = self.get(name)
        if spec is None:
            raise KeyError(f"Kayıtlı yetenek bulunamadı: {name}")
        return spec

    def validate_params(self, name: str, params: dict[str, Any]) -> dict[str, Any]:
        spec = self.require(name)
        if not isinstance(params, dict):
            raise SchemaValidationError(f"{name}: parametreler sözlük (object) olmalı.")
        if spec.read_only:
            params = _clamp_output_bounds(params, spec.input_schema)
        validate_schema(params, spec.input_schema, path=name)
        return dict(params)

    def list_capabilities(
        self,
        *,
        category: str | None = None,
        source: str | None = None,
        max_risk: RiskLevel | None = None,
        only_available: bool = False,
    ) -> list[CapabilitySpec]:
        with self._lock:
            if self._ordered is None:
                self._ordered = tuple(sorted(self._specs.values(), key=lambda s: (s.category, int(s.risk), s.name)))
            specs = self._ordered
        if category is None and source is None and max_risk is None and not only_available:
            return list(specs)
        out: list[CapabilitySpec] = []
        for spec in specs:
            if category is not None and spec.category != category:
                continue
            if source is not None and spec.source != source:
                continue
            if max_risk is not None and spec.risk > max_risk:
                continue
            if only_available:
                avail, _ = spec.check_available()
                if not avail:
                    continue
            out.append(spec)
        return out

    def discover_summary(self) -> list[dict[str, Any]]:
        """Return structured discovery metadata for UI, diagnostics, and planners."""
        return [spec.to_public_dict() for spec in self.list_capabilities()]

    def capabilities_by_category(self) -> dict[str, list[dict[str, Any]]]:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for item in self.discover_summary():
            grouped.setdefault(item["category"], []).append(item)
        return grouped

    def __len__(self) -> int:
        with self._lock:
            return len(self._specs)


def _is_output_bound(key: str) -> bool:
    return key.startswith("max_") or key.endswith("_chars") or key in ("limit", "max", "top_k", "lines", "settle_ms")


def _clamp_output_bounds(params: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    """Clamp a read-only tool's output-size bound (max_chars, limit...) into its schema range.

    Asking a reader for more text than it serves is not a different request, so the call proceeds at the
    maximum instead of failing; every other field is still validated strictly."""
    props = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(props, dict):
        return params
    out = dict(params)
    for key, value in params.items():
        rule = props.get(key)
        if (not _is_output_bound(key) or not isinstance(rule, dict) or isinstance(value, bool)
                or not isinstance(value, (int, float)) or rule.get("type") not in ("integer", "number")):
            continue
        hi, lo = rule.get("maximum"), rule.get("minimum")
        if isinstance(hi, (int, float)) and value > hi:
            out[key] = hi
        elif isinstance(lo, (int, float)) and value < lo:
            out[key] = lo
    return out
