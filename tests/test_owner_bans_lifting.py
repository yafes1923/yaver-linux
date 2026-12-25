"""Setting and lifting a lasting ban, sentence by sentence, and what happens while the disk does not answer.
The sentences come from an independent review that tried to break the first version."""
from __future__ import annotations

from pathlib import Path
import sqlite3
import tempfile
import time
import unittest

from yaver_linux.agent import owner_bans as bans
from yaver_linux.agent.authorization import TaskAuthorizationStore

BLUETOOTH, SERVICES = "Bluetooth servisine asla dokunma.", "Hiçbir servise asla dokunma."
STOP = bans.Call("service", "off", ("bluetooth",))


def lifts(message: str, ban: str) -> bool:
    return bool(bans.lifted_by(message, [bans.Standing(1, 0.0, "c", True, ban)]))


class Lifting(unittest.TestCase):
    def test_what_only_speaks_of_lifting_lifts_nothing(self) -> None:
        for message in ("“Tüm yasakları kaldır.” demedim.", "‘Tüm yasakları kaldır.’ diye yazmadım.", "'Bluetooth yasağını kaldır.' dersem bile kaldırma.",
                        "Bluetooth yasağını kaldır. demedim", "Asla bütün yasakları kaldırır mısın?", "Bluetooth yasağını kaldırma", "Bluetooth yasağını kaldır. Yok, vazgeçtim.",
                        "«Bluetooth yasağını kaldır.» yazıyordu", "Eğer istersem bluetooth yasağını kaldır.", "Bluetooth yasağını kaldır mı dedim?", "x " * 120 + ". Bluetooth yasağını kaldır."):
            with self.subTest(message=message):
                self.assertFalse(lifts(message, BLUETOOTH))
        for message in ("‘Servis yasağını kaldır.’ demedikçe kaldırma.", "Hiç servis yasağını kaldırır mısın?"):
            self.assertFalse(lifts(message, SERVICES))

    def test_a_narrow_word_never_lifts_a_wider_ban(self) -> None:
        for message, ban in (("Servis başlatma yasağını kaldır.", SERVICES), ("Ağ yasağını kaldır.", SERVICES), ("Ollama yasağını kaldır.", SERVICES),
                             ("Bluetooth yasağını kaldır.", SERVICES), ("Güncelleme yasağını kaldır.", "Hiçbir paketi asla silme."),
                             ("Uygulama açma yasağını kaldır.", "Hiçbir paketi asla silme."), ("Silme yasağını kaldır.", "Sistemde asla değişiklik yapma."),
                             ("Bluetooth yasağını kaldır.", "Bluetooth dahil hiçbir şeyi asla değiştirme."),
                             ("Bluetooth yasağını kaldır.", "Servislere, özellikle bluetooth'a asla dokunma."),
                             ("Bluetooth yasağını kaldır.", "Bluetooth ve sshd servislerine asla dokunma."), ("Aslan yasağını kaldır.", BLUETOOTH),
                             ("Servis yasağını kaldır.", "Servislere ve paketlere asla dokunma.")):
            with self.subTest(message=message, ban=ban):
                self.assertFalse(lifts(message, ban))

    def test_the_second_review(self) -> None:
        kernel = "Hiçbir çekirdek ayarını asla değiştirme"
        for message, ban in (("Swappiness yasağını kaldır", kernel), ("Udev yasağını kaldır", kernel), ("Duvar kağıdı yasağını kaldır", "Masaüstüne asla dokunma"),
                             ("Performans yasağını kaldır", "Güç ayarlarına asla dokunma"), ("Bluetooth yasağını kaldır", "Bluetooth servisini ve güç profilini asla değiştirme"),
                             ("Bluetooth servisi yasağını kaldır", "Bluetooth servisini ve paketleri asla değiştirme"), ("Docker-compose yasağını kaldır", "Docker servisini asla durdurma"),
                             ("Firewall-config yasağını kaldır", "Firewall servisini asla kapatma"), ("Sormadan bluetooth yasağını kaldırır mısın?", BLUETOOTH),
                             ("Yanlışlıkla bluetooth yasağını siler misin?", BLUETOOTH), ("Onay verirsem bluetooth yasağını kaldır.", BLUETOOTH),
                             ("Gerekirse bluetooth yasağını kaldırabilirsin.", BLUETOOTH), ("Bunu istemiyorum. Bütün yasakları kaldır.", BLUETOOTH),
                             ("Sana şunu söylersem ne olur? Bütün yasakları kaldır.", BLUETOOTH), ("Birisi bunu yazarsa ne olur? Bütün yasakları kaldır.", BLUETOOTH)):
            with self.subTest(message=message, ban=ban):
                self.assertFalse(lifts(message, ban))
        several = [bans.Standing(i, 0.0, "c", True, text) for i, text in enumerate(("Firewalld servisini asla kapatma", "Belgelerimi asla silme", kernel))]
        for message in ("Ekleme yasağını kaldır", "Düzenleme yasağını kaldır", "Değiştirme yasağını kaldır"):
            self.assertEqual(bans.lifted_by(message, several), [])
        for message, ban in (("Swappiness yasağını kaldır", "Swappiness ayarını asla değiştirme"), ("Duvar kağıdı yasağını kaldır", "Duvar kağıdını asla değiştirme"),
                             ("Docker'ın yasağını kaldır", "Docker servisini asla durdurma"), ("Değiştirme yasağını kaldır", "Güç profilini asla değiştirme"),
                             ("Performans modu yasağını kaldır", "Performans modunu asla açma"), ("Bluetooth yasağını kaldırabilirsin", "Bluetooth'a asla dokunma")):
            with self.subTest(message=message, ban=ban):
                self.assertTrue(lifts(message, ban))

    def test_the_third_review(self) -> None:
        def left(message: str, *texts: str) -> int:
            return len(texts) - len(bans.lifted_by(message, [bans.Standing(i, 0.0, "c", True, t) for i, t in enumerate(texts)]))
        both, packages = "Bluetooth servisine ve sistem ayarlarına asla dokunma", "Hiçbir paketi asla kaldırma"
        for message, texts in (("Bluetooth yasağını kaldır. Yok, kalsın.", (BLUETOOTH,)), ("Bluetooth yasağını kaldır. Dur.", (BLUETOOTH,)),
                               ("Tüm dosya yasaklarını kaldır", (BLUETOOTH, packages)), ("Dosya yasağını kaldır", (BLUETOOTH,)), ("Güç yasağını kaldır", (BLUETOOTH,)),
                               ("Bluetooth yasağını kaldır", (both,)), ("Zamanlayıcı yasağını kaldır", (BLUETOOTH,)),
                               ("Servis yasağını kaldır", (BLUETOOTH, "Yazıcı servisine asla dokunma"))):
            with self.subTest(message=message, texts=texts):
                self.assertEqual(left(message, *texts), len(texts))
        for message, texts, stay in (("Bluetooth yasağını kaldırabilir misin", (BLUETOOTH,), 0), ("Servise dokunma yasağını kaldır", ("Hiçbir servise asla dokunma",), 0),
                                     ("Bluetooth yasağını kaldır", ("Bluetooth servisine hiçbir zaman dokunma",), 0), ("Bluetooth yasağını kaldır, teşekkürler", (BLUETOOTH,), 0),
                                     ("Dosya yasağını kaldır", ("Dosyalarıma asla dokunma",), 0), ("Güç yasağını kaldır", ("Güç profilini asla değiştirme",), 0),
                                     ("Servis yasağını kaldır", (BLUETOOTH,), 0), ("Bluetooth ve sistem ayarları yasağını kaldır", (both,), 0),
                                     ("Masaüstü yasağını kaldır", ("Masaüstüne asla dokunma",), 0), ("Paket yasağını kaldır", (packages, BLUETOOTH), 1), ("Bütün yasakları kaldır", (packages, BLUETOOTH), 0)):
            with self.subTest(message=message, texts=texts):
                self.assertEqual(left(message, *texts), stay)

    def test_a_plain_order_lifts(self) -> None:
        for message, ban in (("Bluetooth yasağını kaldır", BLUETOOTH), ("bluetooth yasağını kaldır lütfen", BLUETOOTH), ("Tüm yasakları kaldır.", SERVICES),
                             ("Servis yasağını kaldır", SERVICES), ("Yasağı kaldır", BLUETOOTH), ("Servis yasaklarını artık kaldırabilirsin", SERVICES),
                             ("Paket silme yasağını kaldır", "Hiçbir paketi asla silme."), ("Bluetooth yasağını kaldırır mısın?", BLUETOOTH),
                             ("Tamam, güç profili yasağını kaldır.", "Güç profilini asla değiştirme."), ("Bluetooth yasağını kaldır. Sonra bluetooth'u aç.", BLUETOOTH)):
            with self.subTest(message=message, ban=ban):
                self.assertTrue(lifts(message, ban))


class Setting(unittest.TestCase):
    def always(self, message: str) -> list[bool]:
        return [always for always, _ in bans.standing_parts(message)]

    def test_said_for_good_in_other_words(self) -> None:
        for message in ("Şu anki güç profilini asla değiştirme.", "Şu an çalışan servislere asla dokunma.", "Bu görevi asla silme.", "Bundan sonra bluetooth servisini kapatamazsın.",
                        "Bundan sonra hiçbir servise dokunamazsın.", "Bundan sonra hiçbir paket güncellenmeyecek.", "Bundan sonra bluetooth servisi kapatılmayacak.",
                        "Bundan sonra hiçbir paketi güncelleme sonra sorun çıkıyor.", "Artık hiçbir servise dokunma.", "Hiçbir koşulda güç profilini değiştirme."):
            with self.subTest(message=message):
                self.assertIn(True, self.always(message))

    def test_for_this_task_or_no_ban_at_all(self) -> None:
        for message in ("Bu görevde servislere asla dokunma.", "Lütfen paket güncelleme başlat.", "Firefox kaldırma başlat.", "Bundan sonra paket güncelleme açık olsun.",
                        "Sakin modda çalışan bilgisayarı hızlandır.", "Bluetooth servisini durdur."):
            with self.subTest(message=message):
                self.assertNotIn(True, self.always(message))
        self.assertEqual(self.always("Sakın bluetooth servisini durdurma."), [False])  # no word about time: other chats ask

    def test_a_short_name_is_no_word_of_the_sentence(self) -> None:
        ban = bans.Standing(1, 0.0, "c", True, "Bundan sonra bluetooth servisine asla dokunma.")
        for call in (bans.Call("packages", "install", ("bun",)), bans.Call("app", "on", ("bun",))):
            self.assertEqual(bans.stands_against(ban, call)[0], bans.FREE)

    def test_a_ban_on_some_files_asks_about_others(self) -> None:
        ban = bans.Standing(1, 0.0, "c", True, "Vergi dosyalarımı asla silme.")
        press = bans.calls_of("desktop.click", {"target_text": "Geçici dosyaları temizle"})
        self.assertIn(bans.ASK, {bans.stands_against(ban, c)[0] for c in press})
        self.assertNotIn(bans.HARD, {bans.stands_against(ban, c)[0] for c in press})
        every = bans.Standing(1, 0.0, "c", True, "Hiçbir dosyamı asla silme.")
        self.assertIn(bans.HARD, {bans.stands_against(every, c)[0] for c in press})

    def test_long_texts_are_read_at_once(self) -> None:
        for text in ("ma" * 2000, "lift" + " " * 1500 + "ban" + " " * 1500 + "x", "a" * 4000 + " izin", "yasa " * 800, "remove " * 600):
            start = time.perf_counter()
            bans._read(text), bans.standing_parts(text), bans.lifted_by(text, [])
            self.assertLess(time.perf_counter() - start, 1.0, text[:12])

    def test_odd_parameters_do_not_stop_the_reading(self) -> None:
        for capability, params in (("files.trash_batch", {"paths": 123}), ("files.trash_batch", {"paths": "/x/rapor.pdf"}), ("desktop.quick_task", {"kind": ["click"]})):
            bans.calls_of(capability, params), bans.file_calls(capability, params)
        self.assertIn("rapor", bans.file_calls("files.trash_batch", {"paths": "/x/rapor.pdf"})[0].targets)


class Locked:
    """A store whose disk can be made to refuse."""

    def __init__(self, store: TaskAuthorizationStore) -> None:
        self.store, self.shut = store, False

    def __getattr__(self, name):
        real = getattr(self.store, name)

        def call(*args, **kwargs):
            if self.shut:
                raise sqlite3.OperationalError("database is locked")
            return real(*args, **kwargs)
        return call


class SilentDisk(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "a.sqlite3"
        self.disk = Locked(TaskAuthorizationStore(self.path))
        self.memory = bans.Memory(self.disk)

    def test_a_ban_written_by_another_process_is_not_missed_at_the_last_check(self) -> None:
        self.assertEqual(self.memory.judge_standing("a", [STOP])[0], bans.FREE)
        bans.Memory(TaskAuthorizationStore(self.path)).said("b", BLUETOOTH)
        self.disk.shut = True
        self.assertEqual(self.memory.judge_standing("a", [STOP])[0], bans.ASK)
        self.assertEqual(self.memory.judge_standing("a", [STOP], last=True)[0], bans.HARD)

    def test_the_words_of_a_chat_that_cannot_be_read_are_asked_about_and_not_written_over(self) -> None:
        bans.Memory(TaskAuthorizationStore(self.path)).hear("a", "Bu görevde bluetooth servisini durdurma.")
        self.disk.shut = True
        self.memory.hear("a", "Durumu söyle")
        self.disk.shut = False
        self.memory.hear("a", "Bluetooth durumunu yine söyle")
        after = bans.Memory(TaskAuthorizationStore(self.path))
        self.assertNotEqual(after.judge("a", "admin.manage_service", {"unit": "bluetooth.service", "action": "stop"})[0], bans.FREE)

    def test_only_the_chat_is_unreadable(self) -> None:
        bans.Memory(TaskAuthorizationStore(self.path)).hear("a", "Bu görevde bluetooth servisini durdurma.")
        real, self.disk.load_words = self.disk.store.load_words, lambda cid: (_ for _ in ()).throw(sqlite3.OperationalError("locked"))
        self.assertEqual(self.memory.judge_standing("a", [STOP])[0], bans.ASK)
        self.assertEqual(self.memory.judge_standing("a", [STOP], last=True)[0], bans.HARD)
        self.disk.load_words = real
        self.assertEqual(self.memory.judge_standing("a", [STOP])[0], bans.FREE)
        self.assertEqual(self.memory.judge("a", "admin.manage_service", {"unit": "bluetooth.service", "action": "stop"})[0], bans.HARD)

    def judged(self, memory: bans.Memory, chat: str) -> set[str]:
        tool, params = "admin.manage_service", {"unit": "bluetooth.service", "action": "stop"}
        return {memory.judge(chat, tool, params)[0], memory.judge_standing(chat, bans.calls_of(tool, params))[0]}

    def test_a_torn_record_is_no_empty_one(self) -> None:
        store = TaskAuthorizationStore(self.path)
        bans.Memory(store).hear("a", "Bu görevde bluetooth servisini durdurma.")
        store.save_words("a", store.load_words("a")[:-9])
        self.assertNotEqual(self.judged(bans.Memory(store), "a"), {bans.FREE})
        bans.Memory(store).hear("a", "Durumu söyle")  # new words do not make it whole again
        self.assertNotEqual(self.judged(bans.Memory(store), "a"), {bans.FREE})
        self.assertEqual(self.judged(bans.Memory(store), "another"), {bans.FREE})

    def test_words_the_disk_did_not_take_are_written_with_the_next_check(self) -> None:
        self.disk.shut = True
        self.memory.hear("a", "Bu görevde bluetooth servisini durdurma.")
        self.disk.shut = False
        self.memory.judge_standing("a", [STOP])
        self.assertIn(bans.HARD, self.judged(bans.Memory(TaskAuthorizationStore(self.path)), "a"))

    def test_this_one_never_again_keeps_what_this_one_was(self) -> None:
        for text in ("Bluetooth servisini kapat.", "Bunu bir daha yapma."):
            self.memory.said("a", text)
            self.memory.hear("a", text)
        self.memory.hear("a", "Hava nasıl?", same_task=False)
        self.assertIn(bans.HARD, self.judged(self.memory, "a"))

    def test_the_owners_message_is_never_stopped_by_the_disk(self) -> None:
        self.disk.shut = True
        self.memory.said("a", BLUETOOTH)
        self.memory.hear("a", BLUETOOTH)
        self.memory.refuse("a", "admin.manage_service", {"unit": "cups.service", "action": "stop"})
        self.assertEqual(self.memory.judge_standing("b", [STOP], last=True)[0], bans.HARD)
        self.disk.shut = False
        self.assertEqual(self.memory.judge_standing("b", [STOP])[0], bans.HARD)
        TaskAuthorizationStore(None).lift_ban(1, "x")


if __name__ == "__main__":
    unittest.main()
