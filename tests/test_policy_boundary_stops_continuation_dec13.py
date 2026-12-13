"""A Yaver security-policy refusal is a boundary, not a gap to route around (2026-12-13 18:00 live owner run).

Root cause: asked for the largest folders in the home directory, Codex's `files.size` on a hidden directory was
refused by policy ("PolicyError: Gizli dosya ... erişim kapalı."). The answer honestly said part was unmeasured, so
the ledger opened `text:partial`, ran three "method switch" rounds and the model launched Filelight and asked for
screen sharing to read the same hidden-folder data through the GUI. The refusal text matched no blocker pattern.
"""
import unittest
from types import SimpleNamespace as NS

from yaver_linux.agent.continuation import CompletionLedger

POLICY = "PolicyError: Gizli dosya veya sistem/kimlik dizinlerine ('.*') erişim kapalı."
PARTIAL = "En büyük klasörler: ~/Resimler 41 GiB.\n\nKısmi sonuç: gizli klasörlerin boyutu ölçülemedi."


def rec(cap, ok=True, summary="", digest="", data=None):
    return NS(capability=cap, ok=ok, verified=True if ok else False, denied=False, arguments_digest=digest,
              targets=(), summary_tr=summary or cap, data=data or {}, elapsed_ms=5)


class PolicyBoundaryTests(unittest.TestCase):
    def test_policy_refusal_with_self_declared_partial_stops(self):
        led = CompletionLedger(user_prompt="ev dizinimde en çok yer kaplayan klasörleri bul")
        records = [rec("files.size", digest="pics"), rec("files.size", ok=False, summary=POLICY, digest="local")]
        d = led.evaluate(PARTIAL, records, is_read_only=lambda c: c.startswith("files."))
        self.assertFalse(d.should_continue)
        self.assertEqual(d.reason, "policy_boundary")
        self.assertTrue(d.blocker_detected)

    def test_partial_without_policy_refusal_still_continues(self):
        led = CompletionLedger(user_prompt="ev dizinimde en çok yer kaplayan klasörleri bul")
        records = [rec("files.size", digest="pics"), rec("files.size", ok=False, summary="Zaman aşımı.", digest="x")]
        d = led.evaluate(PARTIAL, records, is_read_only=lambda c: c.startswith("files."))
        self.assertTrue(d.should_continue)

    def test_successful_but_policy_limited_result_also_stops(self):
        # 18:06 live re-run: files.size now states the hidden entries it skipped (ok=True, policy_limited=True); the
        # ledger still ran "method switch" rounds and the model opened Dolphin and asked for screen sharing.
        led = CompletionLedger(user_prompt="Projects klasörüm ne kadar yer kaplıyor")
        records = [rec("files.size", data={"policy_limited": True}, digest="p")]
        d = led.evaluate(PARTIAL, records, is_read_only=lambda c: c.startswith("files."))
        self.assertFalse(d.should_continue)
        self.assertEqual(d.reason, "policy_boundary")


if __name__ == "__main__":
    unittest.main()
