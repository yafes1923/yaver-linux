"""eMMC wear, sensors without the lm-sensors package and memory thresholds, on a small synthetic computer (Debian 13, N3350, 3 GB)."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from yaver_linux import system_info as si, workload_state
from yaver_linux.agent import guardian
from yaver_linux.jobs import JsonWorker
from yaver_linux.security import PolicyError
from yaver_linux.ssd_health import evaluate_smart_payload, evaluate_ssd_device


def put(root, files):
    for name, text in files.items():
        path = Path(root, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


class TmpTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)


class EmmcTest(TmpTest):
    def chip(self, life="0x02 0x01", eol="0x01", kind="MMC"):
        put(self.root, {"mmcblk0/size": "61071360", "mmcblk0/device/type": kind, "mmcblk0/device/name": "DF4032",
                        "mmcblk0boot0/size": "8192", "mmcblk0/queue/rotational": "0"})
        if life is not None:
            put(self.root, {"mmcblk0/device/life_time": life + "\n", "mmcblk0/device/pre_eol_info": eol + "\n"})
        drives = si.read_emmc_health(self.root)
        self.assertEqual(len(drives), 1)
        return drives[0]

    def test_what_the_chip_says(self):
        for life, eol, status, text in (("0x02 0x01", "0x01", "healthy", "%10–20"), ("0x01 0x09", "0x01", "attention", "%80–90"),
                                        ("0x0b 0x01", "0x01", "critical", "üzeri"), ("0x03 0x03", "0x03", "critical", "%20–30"),
                                        ("0x03 0x03", "0x02", "attention", "%20–30")):
            seen = evaluate_ssd_device(self.chip(life, eol))
            self.assertEqual(seen["status"], status, life)
            self.assertIn(text, seen["wear_text_tr"])
            self.assertTrue(seen["spoken_tr"].startswith("eMMC sağlığı"))

    def test_nothing_is_made_up(self):
        for drive in (self.chip("0x00 0x00", "0x00"),):
            seen = evaluate_ssd_device(drive)
            self.assertEqual((seen["status"], seen["wear_pct"]), ("unverified", None))
        (self.root / "mmcblk0/device/life_time").unlink()
        old = si.read_emmc_health(self.root)[0]
        self.assertEqual((old["health_gap"], old["smart_available"]), ("unsupported", False))
        with mock.patch.object(Path, "read_text", side_effect=PermissionError):
            pass
        real = Path.read_text
        with mock.patch.object(Path, "read_text", lambda p, *a, **k: (_ for _ in ()).throw(PermissionError()) if p.name == "life_time" else real(p, *a, **k)):
            self.assertEqual(si.read_emmc_health(self.root)[0]["health_gap"], "permission")

    def test_an_sd_card_is_not_an_emmc(self):
        self.assertEqual(self.chip(None, kind="SD")["interface"], "SD kart")
        self.assertEqual(si.disk_type("/dev/mmcblk0", self.root), "SD kart")

    def test_names(self):
        self.chip()
        self.assertEqual((si.disk_type("/dev/mmcblk0", self.root), si.disk_model("/dev/mmcblk0", self.root)), ("eMMC", "DF4032"))
        self.assertEqual([d["name"] for d in si.disk_inventory(self.root)], ["mmcblk0"])

    def test_no_smart_query_is_sent(self):
        drive = self.chip()
        with mock.patch.object(si, "collect_storage_health", return_value={"drives": [drive]}), mock.patch.object(guardian.subprocess, "run") as run:
            smart = guardian.read_smart_status()
        run.assert_not_called()
        self.assertEqual((smart["available"], smart["smart_applies"]), (True, False))
        self.assertEqual(evaluate_smart_payload(smart)["status"], "healthy")
        from yaver_linux.actions import catalog
        source = Path(catalog.__file__).read_text(encoding="utf-8")
        self.assertIn("eMMC ve SD kart SMART desteklemez", source)

    def test_beside_an_nvme_disk_both_are_judged(self):
        nvme = {"kind": "nvme", "interface": "NVMe", "smart_available": True, "full_smart_available": True, "wear_percentage_used": 4, "media_errors": 0,
                "smart_updated_epoch": int(__import__("time").time())}
        with mock.patch.object(si, "collect_storage_health", return_value={"drives": [nvme, self.chip("0x0b 0x0b")]}):
            smart = guardian.read_smart_status()
        self.assertEqual(len(smart["devices"]), 2)
        self.assertEqual(evaluate_smart_payload(smart)["status"], "critical")


class SensorTest(TmpTest):
    def test_temperatures_without_the_sensors_command(self):
        put(self.root, {"hwmon/hwmon0/name": "coretemp", "hwmon/hwmon0/temp1_label": "Package id 0", "hwmon/hwmon0/temp1_input": "47000",
                        "hwmon/hwmon0/temp1_crit": "105000"})
        real = si.sensor_tree
        with mock.patch.object(guardian.shutil, "which", return_value=None), mock.patch.object(si, "sensor_tree", lambda: real(self.root)):
            temps = guardian.read_sensors_temps()
        self.assertEqual((temps["cpu_c"], temps["hw_limits"]["cpu_crit"], temps["available"]), (47.0, 105.0, True))
        self.assertIsNone(temps["gpu_edge_c"])

    def test_the_thermal_zone_when_there_is_no_hwmon_sensor(self):
        put(self.root, {"thermal/thermal_zone0/type": "acpitz", "thermal/thermal_zone0/temp": "30000",
                        "thermal/thermal_zone1/type": "x86_pkg_temp", "thermal/thermal_zone1/temp": "51000"})
        self.assertEqual(si.cpu_zone_temp(self.root / "thermal"), 51.0)
        self.assertEqual(si.sensor_tree(self.root)["coretemp-thermal_zone"]["Package id 0"]["temp1_input"], 51.0)

    def test_why_it_is_missing(self):
        put(self.root, {"cpuinfo": "vendor_id : GenuineIntel\nflags\t\t: fpu dtherm\n", "drm/card0/device/uevent": "DRIVER=i915\n"})
        gap = lambda part: si.sensor_gap(part, sysclass=self.root, cpuinfo=self.root / "cpuinfo")
        self.assertIn("coretemp", gap("cpu"))
        self.assertIn("tümleşik", gap("gpu"))
        self.assertIn("NVMe disk yok", gap("nvme"))
        put(self.root, {"cpuinfo": "flags : fpu hypervisor\n"})
        self.assertIn("sanal", gap("cpu"))
        put(self.root, {"hwmon/hwmon0/name": "coretemp", "hwmon/hwmon0/temp1_input": ""})
        self.assertIn("arızası", gap("cpu"))
        self.assertEqual(si.sensor_tree(self.root), {})


class MemoryTest(unittest.TestCase):
    def test_the_small_speech_model_is_used_when_it_is_there(self):
        from yaver_linux.audio import conversation
        voice = SimpleNamespace(sttModel="/m/faster-whisper-large-v3-turbo")
        small = "/m/faster-whisper-base"
        for light, there, model in ((True, True, small), (True, False, voice.sttModel), (False, True, voice.sttModel)):
            with (mock.patch.object(workload_state, "light_profile", return_value=light),
                  mock.patch.object(conversation, "stt_files", side_effect=None if there else ValueError, return_value=small)):
                self.assertEqual(conversation.VoiceConversation._fitting_stt_model(voice), model)

    def test_voice_models_do_not_wait_long_beside_a_task(self):
        from yaver_linux.audio.conversation import VoiceConversation
        for light, hold in ((True, 8_000), (False, 60_000)):
            stt, tts = JsonWorker("x"), mock.Mock()
            voice = SimpleNamespace(stt=stt, tts=tts)
            with (mock.patch.object(workload_state, "light_profile", return_value=light),
                  mock.patch.object(workload_state, "is_gaming_active", return_value=False),
                  mock.patch.object(workload_state, "read_memory_pressure", return_value={"level": "normal"})):
                VoiceConversation._set_workers_keep_warm(voice, True)
            self.assertEqual(stt.idle_timer.interval(), hold)
            tts.set_keep_warm.assert_called_once_with(True, warm_idle_ms=hold, default_idle_ms=25_000)

    def test_a_small_computer_is_not_always_short_of_memory(self):
        real = Path.read_text
        def meminfo(total, free):
            def read(p, *a, **k):
                if str(p) == "/proc/meminfo":
                    return f"MemTotal: {total * 1024} kB\nMemFree: 1 kB\nMemAvailable: {free * 1024} kB\n"
                return "" if str(p) == "/proc/pressure/memory" else real(p, *a, **k)
            with mock.patch.object(Path, "read_text", read):
                return workload_state.read_memory_pressure()["memory_pressure"]
        self.assertFalse(meminfo(2800, 1100))
        self.assertTrue(meminfo(2800, 400))
        self.assertTrue(meminfo(32000, 2000))
        self.assertFalse(meminfo(32000, 4000))


if __name__ == "__main__":
    unittest.main()
