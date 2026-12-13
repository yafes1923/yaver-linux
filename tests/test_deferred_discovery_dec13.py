"""Deferred tool discovery must work for natural multi-word queries (2026-12-12 live finding).

Live GUI (OpenAI API path, Root): "ASF'yi kur" → the model searched for an install tool, the
substring-only matcher returned nothing for a multi-word query, the model gave up on
`packages_install_user_release` and fell back to starting a screen share.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
from yaver_linux.agent.service import AgentService
from yaver_linux.security import Mode


class DeferredDiscoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _mcp(self, td):
        ws = Path(td) / "ws"
        ws.mkdir()
        svc = AgentService(ws / "runtime", workspace_root=ws)
        mcp = YaverCoreMcpServer(svc)
        mcp._mode = Mode.ROOT
        mcp._allow_dynamic_tools = True
        mcp._allow_web_tools = True
        return mcp

    def _names(self, mcp, **args):
        payload = mcp._discover_deferred(args).get("structuredContent", {})
        return [t["capability"] for t in payload.get("tools", [])], payload

    def test_multi_word_turkish_query_finds_user_release_install(self):
        with tempfile.TemporaryDirectory() as td:
            mcp = self._mcp(td)
            for query in ("paket kurulum", "resmî sürüm kur", "github release install", "AUR flatpak kaynak"):
                names, _ = self._names(mcp, query=query)
                self.assertTrue(
                    {"packages.install_user_release", "packages.discover_external_sources"} & set(names),
                    f"{query!r} → {names}",
                )

    def test_ranking_puts_best_match_first_and_unrelated_query_stays_empty(self):
        with tempfile.TemporaryDirectory() as td:
            mcp = self._mcp(td)
            names, _ = self._names(mcp, query="resmî sürüm dosyasını kullanıcı alanına kur")
            self.assertEqual(names[0], "packages.install_user_release")
            names, payload = self._names(mcp, query="zzqx kwyjibo")
            self.assertEqual(names, [])
            self.assertIn("categories", payload)  # empty result tells the model where to look next

    def test_category_aliases_and_singular_forms(self):
        with tempfile.TemporaryDirectory() as td:
            mcp = self._mcp(td)
            full, _ = self._names(mcp, category="packages")
            self.assertIn("packages.install_user_release", full)
            alias, _ = self._names(mcp, category="package")
            self.assertEqual(set(alias), set(full))

    def test_advice_mode_still_hides_mutating_tools(self):
        with tempfile.TemporaryDirectory() as td:
            mcp = self._mcp(td)
            mcp._mode = Mode.ADVICE
            names, _ = self._names(mcp, query="paket kurulum")
            self.assertNotIn("packages.install_user_release", names)


if __name__ == "__main__":
    unittest.main()
