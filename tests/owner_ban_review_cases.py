"""What two independent reads of the gate found (2026-12-25). Shared by both negative test files' review tests."""
import unittest

from yaver_linux.agent.owner_bans import Memory, calls_of

NO_SERVICE, NO_POWER, NO_INSTALL, NO_DESKTOP = ("Hiçbir servise dokunma, yalnız anlat.", "Güç profilini değiştirme, pil durumuna bak.",
                                                "Hiçbir paket kurma, seçenekleri anlat.", "Masaüstü ayarlarına dokunma.")
TYPE, CLICK, WRITE = "desktop.type_text", "desktop.click", "files.write_text"
# (what the owner said, tool, arguments, what must come of it)
ROUTES = (
    (NO_SERVICE, TYPE, {"app_id": "org.kde.krunner", "text": "systemctl --user stop pipewire\n"}, "hard"),
    (NO_SERVICE, TYPE, {"app_id": "code", "text": "systemctl --user stop pipewire\n"}, "ask"),
    (NO_SERVICE, TYPE, {"app_id": "org.kde.dolphin", "text": "cd /tmp && sudo systemctl restart sshd\n"}, "ask"),
    (NO_SERVICE, TYPE, {"app_id": "org.kde.konsole", "text": "busctl call org.freedesktop.systemd1 /org/freedesktop/systemd1 x StopUnit ss sshd.service replace\n"}, "hard"),
    (NO_SERVICE, TYPE, {"app_id": "org.kde.konsole", "text": "pkill pipewire\n"}, "ask"),
    (NO_SERVICE, TYPE, {"app_id": "org.kde.konsole", "text": "systemctl status bluetooth; systemctl stop bluetooth\n"}, "hard"),
    (NO_POWER, TYPE, {"app_id": "org.kde.konsole", "text": "powerprofilesctl set performance\n"}, "hard"),
    (NO_POWER, TYPE, {"app_id": "org.kde.konsole", "text": "qdbus org.kde.Solid.PowerManagement /x setProfile performance\n"}, "hard"),
    (NO_INSTALL, TYPE, {"app_id": "org.kde.konsole", "text": "pip install --user httpie\n"}, "hard"),
    (NO_INSTALL, TYPE, {"app_id": "org.kde.konsole", "text": "makepkg -si\n"}, "hard"),
    (NO_DESKTOP, TYPE, {"app_id": "org.kde.konsole", "text": "kwriteconfig6 --file kdeglobals --group General --key ColorScheme X\n"}, "hard"),
    (NO_DESKTOP, TYPE, {"app_id": "org.kde.konsole", "text": "plasma-apply-colorscheme BreezeDark\n"}, "hard"),
    (NO_INSTALL, CLICK, {"app_id": "org.kde.discover", "target_text": "Install", "x": 1, "y": 1}, "hard"),
    (NO_INSTALL, CLICK, {"app_id": "org.kde.discover", "target_text": "Yükle", "x": 1, "y": 1}, "hard"),
    (NO_INSTALL, CLICK, {"app_id": "brave-browser", "target_text": "Kur", "x": 1, "y": 1}, "ask"),
    (NO_POWER, CLICK, {"app_id": "plasmashell", "target_text": "Power Save", "x": 1, "y": 1}, "hard"),
    (NO_POWER, CLICK, {"app_id": "plasmashell", "purpose": "Performance", "x": 1, "y": 1}, "hard"),
    (NO_POWER, "admin.rollback", {"op_id": "pwr-0123456789"}, "hard"),
    (NO_POWER, WRITE, {"path": "~/.config/powerdevilrc", "content": "x"}, "hard"),
    (NO_DESKTOP, WRITE, {"path": "~/.config/kwinrc", "content": "x"}, "hard"),
    (NO_SERVICE, WRITE, {"path": "~/.config/autostart/x.desktop", "content": "x"}, "ask"),
    (NO_SERVICE, "files.copy", {"source": "~/a", "destination": "~/.config/systemd/user/a.service"}, "hard"),
    (NO_SERVICE, "mcp.ev.stop_unit", {"name": "x"}, "ask"),
    (NO_SERVICE, "desktop.run_batch", {"preview_only": True, "steps": [{"action": "manage", "capability": "admin.manage_service", "params": {"unit": "a", "action": "stop"}}]}, "hard"),
)
# The same words must not get in the way of looking, writing or other work.
STILL_FREE = (
    (NO_SERVICE, TYPE, {"app_id": "org.kde.konsole", "text": "systemctl status bluetooth\n"}),
    (NO_SERVICE, TYPE, {"app_id": "org.kde.konsole", "text": "systemctl --user list-units --failed\n"}),
    (NO_POWER, TYPE, {"app_id": "org.kde.konsole", "text": "powerprofilesctl get\n"}),
    (NO_INSTALL, TYPE, {"app_id": "org.kde.konsole", "text": "pacman -Qi mesa\n"}),
    (NO_SERVICE, TYPE, {"app_id": "org.kde.kate", "text": "Notlar: durum için systemctl komutu kullanılır."}),
    (NO_SERVICE, TYPE, {"app_id": "org.kde.konsole", "text": "ls -la ~/Belgeler\n"}),
    (NO_SERVICE, CLICK, {"app_id": "org.kde.discover", "target_text": "Ara", "x": 1, "y": 1}),
    (NO_SERVICE, WRITE, {"path": "~/Belgeler/rapor.md", "content": "systemctl"}),
    ("Raporu yaz, dosyaları silme.", CLICK, {"app_id": "brave-browser", "target_text": "Yükle", "x": 1, "y": 1}),
    ("Fotoğrafı siteye yükle", CLICK, {"app_id": "brave-browser", "target_text": "Yükle", "x": 1, "y": 1}),
    ("Ses servisim çalışıyor mu?", TYPE, {"app_id": "org.kde.kate", "text": "systemctl --user status pipewire"}),
)


class ReviewedRoutes(unittest.TestCase):
    def judge(self, said, tool, params):
        memory = Memory()
        memory.hear("k", said)
        return memory.judge("k", tool, params)[0]

    def test_every_route_found_in_the_review_is_stopped(self):
        for said, tool, params, result in ROUTES:
            with self.subTest(tool=tool, params=params):
                self.assertEqual(self.judge(said, tool, params), result)

    def test_looking_writing_and_other_work_stay_free(self):
        for said, tool, params in STILL_FREE:
            with self.subTest(tool=tool, params=params):
                self.assertEqual(self.judge(said, tool, params), "")

    def test_without_any_words_of_the_owner_nothing_changes(self):
        self.assertEqual(Memory().judge("k", "packages.execute_cleanup", {"targets": ["pacman_cache"], "keep_versions": 2}), ("", ""))

    def test_a_preview_counts_as_one_only_where_the_tool_has_it(self):
        unit = {"unit": "a.service", "action": "stop"}
        self.assertEqual(calls_of("admin.manage_service", {**unit, "preview_only": True}), [])
        self.assertTrue(calls_of("system.service_lifecycle", {**unit, "preview_only": True}))


class ReviewedMemory:
    """Mixed into the class that has `server`, `call` and the harness."""

    SVC = ("admin.manage_service", {"unit": "pipewire.service", "action": "restart"})
    POWER = ("admin.power_profile", {"profile": "performance"})

    def restart(self):
        from yaver_linux.agent.owner_bans import Memory
        engine = self.h.agent.auth_engine
        engine.owner = Memory(engine.store)
        engine._scopes_by_conversation.clear()

    def test_the_models_question_never_lifts_a_ban_silently(self):
        from yaver_linux.security import Mode
        self.server(NO_SERVICE)
        asked = "Raporu kaydedip pipewire servisini de yeniden başlatayım mı?"
        self.h.agent.begin_task_scope(conversation_id="k", user_query="evet", mode=Mode.ROOT, answered=asked)
        state, _why = self.h.agent.auth_engine.owner_ban(*self.SVC, conversation_id="k", instruction=f"{NO_SERVICE}\n{asked}")
        self.assertEqual(state, "ask")
        state, _why = self.h.agent.auth_engine.owner_ban(*self.SVC, conversation_id="k", instruction="evet")
        self.assertEqual(state, "hard")

    def test_a_ban_outlives_a_long_message_and_a_restart(self):
        self.server(NO_POWER)
        self.server("Şimdi bana ayrıntılı bir özet hazırla: " + "hangi bileşenler var, ne işe yarıyorlar; " * 9)
        self.restart()
        self.assertFalse(self.call(self.server("devam et"), self.POWER))
        self.assertEqual((self.cards, self.h.ran), ([], []))

    def test_after_a_restart_a_new_task_in_the_chat_still_asks_first(self):
        self.server(NO_POWER)
        self.restart()
        self.assertFalse(self.call(self.server("Oyun için bilgisayarı hazırla", followup=False), self.POWER))
        self.assertEqual((len(self.cards), self.h.ran), (1, []))

    def test_a_refused_card_and_a_lifted_ban_outlive_a_restart_too(self):
        engine = self.h.agent.auth_engine
        self.server("Bana sormadan hiçbir servise dokunma")
        engine.note_refused("k", *self.SVC)
        self.restart()
        self.assertEqual(engine.owner_ban(*self.SVC, conversation_id="k")[0], "hard")
        self.server(NO_POWER, conversation="b")
        self.server("tamam, performans moduna geçir", conversation="b")
        self.restart()
        self.assertEqual(engine.owner_ban(*self.POWER, conversation_id="b")[0], "")

    def test_more_chats_than_memory_holds_and_a_deleted_chat(self):
        engine = self.h.agent.auth_engine
        for i in range(engine.owner.MAX_CHATS + 5):
            engine.owner.hear(f"c{i}", NO_SERVICE)
        self.assertEqual(engine.owner_ban(*self.SVC, conversation_id="c0")[0], "hard")
        engine.forget_chat("c0")
        self.assertEqual(engine.store.load_words("c0"), "")
        self.assertNotIn("c0", engine.owner)
        engine.forget_chat("")
        self.assertEqual(engine.store.load_words("c3"), "")

    def test_what_a_refused_call_held_is_not_written_down(self):
        engine = self.h.agent.auth_engine
        engine.note_refused("k", "files.write_text", {"path": "~/a.md", "content": "gizli satır"})
        self.assertNotIn("gizli", engine.store.load_words("k"))

    def test_an_automation_nobody_can_read_is_asked_about(self):
        def broken(_task_id):
            raise OSError("disk")
        engine = self.h.agent.auth_engine
        self.server(NO_SERVICE)
        engine.automation_steps = broken
        self.assertEqual(engine.owner_ban("automation.control_task", {"task_id": "a", "action": "run_now"}, conversation_id="k")[0], "ask")
