"""Focused tests for the cross-agent quota-resilient handoff checkpoint utility."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


def _load_handoff_module():
    path = Path(__file__).resolve().parents[1] / "tools" / "handoff_checkpoint.py"
    spec = importlib.util.spec_from_file_location("handoff_checkpoint", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class HandoffCheckpointTests(unittest.TestCase):
    def test_never_invents_quota_and_sanitizes_secrets_and_paths(self) -> None:
        mod = _load_handoff_module()
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as fake_home:
            home = Path(fake_home)
            plugin_dir = home / ".claude" / "plugins" / "cache" / "demo" / "1.0"
            plugin_dir.mkdir(parents=True)
            (home / ".claude" / "settings.json").write_text(
                json.dumps({
                    "enabledPlugins": {"demo@mkt": True, "off@mkt": False},
                    "hooks": {"PreToolUse": []},
                }),
                encoding="utf-8",
            )
            (home / ".claude" / "plugins" / "installed_plugins.json").write_text(
                json.dumps({
                    "plugins": {
                        "demo@mkt": [{"version": "1.0", "installPath": str(plugin_dir)}],
                    }
                }),
                encoding="utf-8",
            )

            rec = mod.write_handoff_checkpoint(
                Path(td),
                agent="AGY",
                phase="Faz 6",
                summary_tr="Deneme özeti /home/alice/gizli sk-1234567890abcdef123456",
                completed=["Adım 1 geçti"],
                blocked=["Modem parolası kullanıcı onayı bekliyor"],
                next_steps=["Kalan kabul maddesine geç"],
                home=home,
            )
            self.assertFalse(rec["quota"]["verified"])
            self.assertIn("uydurulmadı", rec["quota"]["summary_tr"])
            self.assertEqual(rec["claude_plugins"]["hooks"], ["PreToolUse"])
            demo_plugin = next(p for p in rec["claude_plugins"]["plugins"] if p["id"] == "demo@mkt")
            self.assertTrue(demo_plugin["enabled"])
            self.assertTrue(demo_plugin["installed_on_disk"])

            md = (Path(td) / "DEVIR_DURUMU.md").read_text(encoding="utf-8")
            self.assertNotIn("/home/alice", md)
            self.assertNotIn("sk-1234567890abcdef123456", md)
            self.assertIn("[GİZLENDİ]", md)
            self.assertIn("demo@mkt", md)
            self.assertTrue((Path(td) / ".dev" / "handoff" / "checkpoints.jsonl").is_file())

    def test_workspace_virtual_alias_maps_safely_and_blocks_traversal(self) -> None:
        from yaver_linux.agent.files import FileOperationService
        from yaver_linux.security import PolicyError

        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as ws:
            svc = FileOperationService(base_root=Path(home), jarvis_workspace=Path(ws))
            resolved = svc.resolve_safe_path("/workspace/tht-rehber.bbcode")
            self.assertEqual(resolved, Path(ws).resolve() / "tht-rehber.bbcode")
            resolved_dir = svc.resolve_safe_path("/workspace")
            self.assertEqual(resolved_dir, Path(ws).resolve())
            with self.assertRaises(PolicyError):
                svc.resolve_safe_path("/workspace/../etc/passwd")


if __name__ == "__main__":
    unittest.main()
