"""The same fake credential must be hidden on every path, and ordinary text must stay untouched."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from yaver_linux import about_info, diagnostics, security, system_events
from yaver_linux.agent import contracts, mcp_client, task_context, web_research
from yaver_linux.agent.files import FileOperationService
from yaver_linux.learning.store import LearningStore
from yaver_linux.security import PolicyError
from yaver_linux.sensitive_text import contains_secret, mask_personal, mask_secrets, mask_tokens
from yaver_linux.storage import EventStore

BODY = "Ab3dEf6hIj9kLm2nOp5qRs8tUv1wXy4z"  # invented; prefixes are joined so that scanners see no key here
TOKENS = {
    "openai": "sk-" + "proj-" + BODY, "openrouter": "sk-" + "or-v1-" + BODY, "nvidia": "nv" + "api-" + BODY,
    "github": "gh" + "p_" + BODY, "github_pat": "github" + "_pat_" + BODY, "aws": "AK" + "IA" + "ABCDEFGHIJ234567",
    "google": "AI" + "za" + BODY, "slack": "xo" + "xb-1234567890-" + BODY[:12], "telegram": "123456789:" + "AA" + BODY,
    "jwt": ".".join(["ey" + "J" + BODY[:16], BODY[:16], BODY[:16]]),
}
LABELLED = {
    "parolam: Kedi!4821x": "Kedi!4821x", "şifre = Gizli#9931": "Gizli#9931", "DB_PASSWORD=Hunter2zz": "Hunter2zz",
    "parolam Kedi4821": "Kedi4821", "API anahtarım: q1w2e3r4t5": "q1w2e3r4t5", "doğrulama kodun 483920": "483920",
    "Cookie: sessionid=" + BODY: BODY, "Authorization: Bearer " + BODY: BODY,
    "https://ali:S3cr3t99@ornek.org/x": "S3cr3t99", "kart 4539 1488 0343 6467": "4539 1488 0343",
    "-----BEGIN " + "PRIVATE KEY-----\n" + BODY + "\n": BODY,
}
PATHS = (security.redact, diagnostics.sanitize, diagnostics.sanitize_export, diagnostics.sanitize_technical_log,
         system_events.sanitize_journal_text, mcp_client.redact_mcp_text, contracts.sanitize_external_output,
         lambda s: task_context.sanitize_context_text(s)[0], about_info.scrub_personal_data)
ORDINARY = ("KCalc sonucu 43.727.941", "commit 9f8e7d6c5b4a39281706f5e4d3c2b1a098765432", "sha256 " + "ab12" * 16,
            "PIN sekmesi nasıl sabitlenir?", "parola yöneticisi öner", "Parola: en az 8 karakter olmalı", "sk-learn kur",
            "token sayısı: 4096", "fatura no 20261219001", "19.12.2026 16:26:35", "hata kodu 404", "şifreleme nedir?")


class SensitiveTextTests(unittest.TestCase):
    def test_every_path_hides_every_credential(self):
        cases = {**{f"Not: {v} tamam": v for v in TOKENS.values()}, **LABELLED}
        for text, secret in cases.items():
            for i, path in enumerate(PATHS):
                self.assertNotIn(secret, str(path(text)), f"path {i}: {text[:24]}")

    def test_ordinary_text_is_untouched(self):
        for text in ORDINARY:
            self.assertEqual(mask_secrets(text), text)
            self.assertEqual(mask_personal(text), text)

    def test_masking_twice_changes_nothing(self):
        for text in list(TOKENS.values()) + list(LABELLED):
            once = mask_secrets(text)
            self.assertEqual(mask_secrets(once), once)

    def test_identity_numbers_stay_readable_for_the_task_but_not_in_records_or_searches(self):
        text = "IBAN TR33 0006 1005 1978 6457 8413 26, kimlik 10000000146, tel 0532 123 45 67"
        self.assertEqual(contracts.sanitize_external_output(text), text)
        stored, _ = task_context.sanitize_context_text(text)
        query, notes = web_research.sanitize_external_query("şu kişi kim " + text)
        for value in ("TR33 0006", "10000000146", "0532 123"):
            self.assertNotIn(value, stored)
            self.assertNotIn(value, query)
        self.assertIn("personal_number", notes)

    def test_secrets_never_leave_as_a_web_search(self):
        for token in TOKENS.values():
            with self.assertRaises(PolicyError):
                web_research.sanitize_external_query("bu ne " + token)

    def test_learning_and_event_log_do_not_store_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = LearningStore(Path(tmp) / "learning.sqlite3")
            for token in TOKENS.values():
                self.assertFalse(store.guard.inspect_text("anahtar " + token).allowed)
            store.close()
            events = EventStore(Path(tmp) / "events")
            events.add("test", "tel 0532 123 45 67 " + " ".join(TOKENS.values()))
            rows = str(sqlite3.connect(Path(tmp) / "events" / "events.sqlite3").execute("select * from events").fetchall())
            for value in (*TOKENS.values(), "0532 123"):
                self.assertNotIn(value, rows)

    def test_writing_a_mask_back_cannot_destroy_the_real_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "ayar.txt"
            f.write_text("sure=30\nAPI_KEY=" + TOKENS["nvidia"] + "\n")
            service = FileOperationService(Path(tmp))
            with self.assertRaises(PolicyError):
                service.patch_text_file("ayar.txt", f.read_text(), "sure=45\nAPI_KEY=[gizlendi]\n")
            self.assertIn(TOKENS["nvidia"], f.read_text())
            service.patch_text_file("ayar.txt", "sure=30", "sure=45")
            self.assertEqual(f.read_text(), "sure=45\nAPI_KEY=" + TOKENS["nvidia"] + "\n")

    def test_owner_message_hides_keys_but_keeps_a_password_given_on_purpose(self):
        for token in TOKENS.values():
            self.assertNotIn(token, mask_tokens("bu anahtar ne işe yarar " + token))
        text = "EvAgim ağına bağlan, parola: Ev12345!"
        self.assertEqual(mask_tokens(text), text)

    def test_pasted_key_is_not_kept_in_history_or_in_the_task_scope(self):
        from yaver_linux.agent.authorization import AuthorizationEngine
        from yaver_linux.agent.policy import Mode
        from yaver_linux.memory_store import MemoryStore
        text = "Şu anahtar hangi servise ait: " + TOKENS["nvidia"]
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "m")
            store.configure(True, True, True)
            store.append_turn("c", [{"role": "user", "text": text}, {"role": "assistant", "text": "Bilmiyorum."}])
            pair = [{"role": "user", "text": text}, {"role": "assistant", "text": "", "turn_id": "t1"}]
            store.begin_turn("d", pair)
            store.finish_turn("d", "t1", [pair[0], {**pair[1], "text": "Anahtar: " + TOKENS["nvidia"]}])
            rows = [tuple(r) for q in ("select text, norm from messages", "select title from conversations")
                    for r in store.db.execute(q).fetchall()]
            self.assertIn("hangi servise ait", str(rows))
            self.assertNotIn(TOKENS["nvidia"].casefold(), str(rows).casefold())
            scope = AuthorizationEngine(db_path=Path(tmp) / "a.sqlite3").begin_task_scope(
                conversation_id="c", user_query=text, mode=Mode.ROOT)
            self.assertNotIn(TOKENS["nvidia"], scope.instruction_text)

    def test_detection_matches_masking(self):
        self.assertTrue(all(contains_secret(t) for t in TOKENS.values()))
        self.assertFalse(any(contains_secret(t) for t in ORDINARY))


if __name__ == "__main__":
    unittest.main()
