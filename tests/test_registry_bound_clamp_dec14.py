"""Read-only tools clamp an over-large output bound to the schema maximum instead of wasting a call
(live 2026-12-14: every forum turn lost one call to 'web.read_pages.max_chars_per_page: en fazla 4000')."""
from __future__ import annotations

import unittest

from yaver_linux.agent.contracts import CapabilitySpec, RiskLevel, SchemaValidationError
from yaver_linux.agent.registry import CapabilityRegistry


def _spec(name, read_only):
    return CapabilitySpec(
        name=name, title_tr="t", description_tr="d", category="web",
        risk=RiskLevel.READ_ONLY if read_only else RiskLevel.MEDIUM, read_only=read_only,
        input_schema={"type": "object", "required": ["url"], "properties": {
            "url": {"type": "string", "maxLength": 20},
            "max_chars_per_page": {"type": "integer", "minimum": 200, "maximum": 4000},
            "limit": {"type": "integer", "minimum": 1, "maximum": 10},
            "count": {"type": "integer", "minimum": 1, "maximum": 3},
        }, "additionalProperties": False},
        handler=lambda p, c, h: {"ok": True},
    )


class BoundClamp(unittest.TestCase):
    def setUp(self):
        self.reg = CapabilityRegistry()
        self.reg.register(_spec("web.read_x", True))
        self.reg.register(_spec("files.do_x", False))

    def test_read_only_output_bounds_are_clamped(self):
        out = self.reg.validate_params("web.read_x", {"url": "https://a", "max_chars_per_page": 12000, "limit": 0})
        self.assertEqual(out["max_chars_per_page"], 4000)
        self.assertEqual(out["limit"], 1)

    def test_other_fields_and_mutating_tools_still_fail(self):
        with self.assertRaises(SchemaValidationError):
            self.reg.validate_params("web.read_x", {"url": "https://a", "count": 9})
        with self.assertRaises(SchemaValidationError):
            self.reg.validate_params("web.read_x", {"url": "x" * 40})
        with self.assertRaises(SchemaValidationError):
            self.reg.validate_params("files.do_x", {"url": "https://a", "max_chars_per_page": 12000})
        with self.assertRaises(SchemaValidationError):
            self.reg.validate_params("web.read_x", {"url": "https://a", "max_chars_per_page": "çok"})


if __name__ == "__main__":
    unittest.main()
