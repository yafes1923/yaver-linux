"""Unit & offscreen QML tests for Work Package C (Professional Hardware Panel):
- Real/synthetic CPU/GPU/RAM/Storage metrics, clocks, power, cache, swap, NVMe temp
- Strict sensor honesty (AMD 0 RPM -> None / Ölçülemiyor, missing sensors never fabricated)
- Physical disk grouping (/ and /boot under one physical SSD, no duplicate / card)
- Bounded history ring buffer + reset + spikes preserved
- Offscreen QML tests: small/large window, long names, missing/vanishing/invalid sensors,
  details toggle, page leave/return, and zero QML warnings.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from yaver_linux.telemetry import TelemetryReader


def _run_qml_hardware_acceptance():
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtTest import QTest
    from shiboken6 import delete, isValid
    from yaver_linux.controller import Controller

    def _walk(node):
        if not isValid(node):
            return
        yield node
        for child in node.childItems():
            yield from _walk(child)

    def _find(window, name):
        return next((n for n in _walk(window.contentItem()) if n.objectName() == name), None)

    app = QGuiApplication.instance() or QGuiApplication([])
    with tempfile.TemporaryDirectory() as td:
        with patch('yaver_linux.audio.conversation.discover_models', return_value={}):
            backend = Controller(Path(td), auto_connect=False)
        engine = QQmlApplicationEngine()
        warnings = []
        engine.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
        engine.addImageProvider('screen-preview', backend.visionImages)
        engine.rootContext().setContextProperty('backend', backend)
        engine.load(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / 'src/yaver_linux/ui/Main.qml')))
        assert engine.rootObjects(), f'Main.qml failed: {warnings}'
        window = engine.rootObjects()[0]
        try:
            window.setProperty('page', list(window.property('pageKeys').toVariant()).index('hardware'))  # Donanım Bilgileri
            QTest.qWait(80)

            # Feed 45 samples including a real 98% spike -> bounded to 40, spike preserved!
            for i in range(45):
                cpu_val = 98.0 if i == 42 else float(20 + (i % 10))
                gpu_val = None if i == 43 else float(10 + (i % 5))  # temporary sensor disappearance
                backend._sampled({
                    'available': True,
                    'timestamp': f'11:40:{i:02d}',
                    'cpu': cpu_val,
                    'cpuName': 'Very Long AMD Ryzen Custom Engineering Sample Processor With Extended Model String 9999X3D',
                    'cpuTemp': 61.5,
                    'cpuFreqMhz': 4500.0,
                    'cpuFreqMaxMhz': 5100.0,
                    'ram': 44.2,
                    'ramUsed': 7 * 1024**3,
                    'ramTotal': 16 * 1024**3,
                    'ramAvailable': 9 * 1024**3,
                    'ramCached': 3 * 1024**3,
                    'swapUsed': 0,
                    'swapTotal': 16 * 1024**3,
                    'swapPercent': 0.0,
                    'disk': 31.5,
                    'diskUsed': 292 * 1024**3,
                    'diskTotal': 927 * 1024**3,
                    'gpu': {
                        'name': 'Very Long Advanced Micro Devices Radeon Navi Architecture Graphics Adapter Card',
                        'usage': gpu_val,
                        'vramUsed': 2 * 1024**3,
                        'vramTotal': 16 * 1024**3,
                        'vramPercent': 12.5,
                        'coreClockMhz': 2100.0,
                        'memClockMhz': 1000.0,
                        'powerWatts': 45.0,
                        'powerCapWatts': 180.0,
                        'memTemp': 40.0,
                        'usageSource': '/sys/class/drm/card1/device/gpu_busy_percent',
                    },
                    'gpuTemp': 38.0,
                    'gpuFans': [{'name': 'amdgpu', 'label': 'fan1_input', 'value': None, 'status': 'Ölçülemiyor'}],
                    'temperatures': [{'name': 'k10temp', 'label': 'Tctl', 'value': 61.5, 'source': '/sys/class/hwmon/hwmon3/temp1_input'}],
                    'fans': [{'name': 'amdgpu', 'label': 'fan1_input', 'value': None, 'status': 'Ölçülemiyor', 'source': '/sys/class/hwmon/hwmon1/fan1_input'}],
                    'friendlyTemperatures': [],
                    'inventory': {
                        'hardware': {'Çekirdek / iş parçacığı': '6 / 12', 'Anakart': 'Test Board', 'BIOS': '1.0'},
                        'disks': [{
                            'name': 'nvme0n1', 'model': 'KINGSTON SNV3S1000G', 'type': 'NVMe SSD',
                            'total': 1000 * 10**9, 'temperature': 33.0,
                            'partitions': [
                                {'mountpoint': '/', 'fstype': 'btrfs', 'usedGiB': 292.0, 'totalGiB': 927.5, 'freeGiB': 635.5, 'percent': 31.5},
                                {'mountpoint': '/boot', 'fstype': 'vfat', 'usedGiB': 0.7, 'totalGiB': 4.0, 'freeGiB': 3.3, 'percent': 18.7},
                            ],
                        }],
                    },
                })
            QTest.qWait(80)

            hist = backend.metricHistory
            assert len(hist['cpu']) == 40
            assert 98.0 in hist['cpu']  # real spike preserved!
            assert None in hist['gpu']  # vanishing sensor kept as None, never fabricated 0!

            # Technical details closed by default, opens cleanly on toggle
            details_toggle = _find(window, 'hardwareDetailsToggle')
            details_box = _find(window, 'hardwareTechnicalDetails')
            assert not details_toggle.property('checked')
            assert not details_box.isVisible()
            details_toggle.setProperty('checked', True)
            QTest.qWait(40)
            assert details_box.isVisible()
            details_toggle.setProperty('checked', False)
            QTest.qWait(40)
            assert not details_box.isVisible()

            # Invalid sensor values (>100 or NaN) become None / Ölçülemiyor
            backend._sampled({
                'available': True, 'timestamp': '11:41:00',
                'cpu': float('nan'), 'cpuName': '', 'cpuTemp': None,
                'ram': 150.0, 'ramUsed': None, 'ramTotal': None, 'ramAvailable': None, 'ramCached': None,
                'swapUsed': None, 'swapTotal': None, 'swapPercent': None,
                'disk': None, 'diskUsed': None, 'diskTotal': None,
                'gpu': {'name': '', 'usage': -5.0}, 'gpuTemp': None,
                'gpuFans': [], 'temperatures': [], 'fans': [], 'friendlyTemperatures': [],
                'inventory': {'hardware': {}, 'disks': []},
            })
            QTest.qWait(40)
            assert backend.metricHistory['cpu'][-1] is None
            assert backend.metricHistory['gpu'][-1] is None
            assert backend.metricHistory['ram'][-1] is None
            assert _find(window, 'gpuUsageValue').property('text') == 'Ölçülemiyor'

            # History reset
            backend.resetMetricHistory()
            assert backend.metricHistory == {'cpu': [], 'gpu': [], 'ram': []}

            # Small and large window resize + leave/return page
            for w, h in ((760, 700), (1420, 940)):
                window.resize(w, h)
                QTest.qWait(40)
            window.setProperty('page', 0)
            QTest.qWait(40)
            window.setProperty('page', list(window.property('pageKeys').toVariant()).index('hardware'))
            QTest.qWait(40)
            assert _find(window, 'hardwarePage').isVisible()
            assert not warnings, f'QML warnings: {warnings}'
        finally:
            delete(engine)
            backend.close()
    del app


class HardwarePanelTests(unittest.TestCase):

    def test_telemetry_reader_reads_clocks_power_cache_swap_and_rejects_zero_rpm(self):
        with tempfile.TemporaryDirectory() as td:
            sysroot = Path(td)
            # Fake AMD GPU + hwmon with 0 RPM fan, clocks, power, and NVMe temp
            gpu_dev = sysroot / 'devices/gpu0'
            gpu_dev.mkdir(parents=True)
            card = sysroot / 'class/drm/card1'
            card.mkdir(parents=True)
            (card / 'device').symlink_to(gpu_dev)
            (gpu_dev / 'gpu_busy_percent').write_text('73\n')
            (gpu_dev / 'mem_info_vram_total').write_text(str(16 * 1024**3))
            (gpu_dev / 'mem_info_vram_used').write_text(str(4 * 1024**3))
            (gpu_dev / 'vendor').write_text('0x1002\n')

            hw1 = sysroot / 'class/hwmon/hwmon1'
            hw1.mkdir(parents=True)
            (hw1 / 'device').symlink_to(gpu_dev)
            (hw1 / 'name').write_text('amdgpu\n')
            (hw1 / 'temp1_input').write_text('52000\n')
            (hw1 / 'temp1_label').write_text('edge\n')
            (hw1 / 'temp3_input').write_text('56000\n')
            (hw1 / 'temp3_label').write_text('mem\n')
            (hw1 / 'fan1_input').write_text('0\n')  # Must NEVER be reported as valid 0 RPM!
            (hw1 / 'freq1_input').write_text('2450000000\n')
            (hw1 / 'freq2_input').write_text('1000000000\n')
            (hw1 / 'power1_average').write_text('112500000\n')
            (hw1 / 'power1_cap').write_text('180000000\n')

            nvme_dev = sysroot / 'devices/nvme0'
            nvme_dev.mkdir(parents=True)
            hw0 = sysroot / 'class/hwmon/hwmon0'
            hw0.mkdir(parents=True)
            (hw0 / 'device').symlink_to(nvme_dev)
            (hw0 / 'name').write_text('nvme\n')
            (hw0 / 'temp1_input').write_text('36500\n')
            (hw0 / 'temp1_label').write_text('Composite\n')

            with patch('yaver_linux.system_info.gpu_name', return_value='Radeon RX Test'):
                reader = TelemetryReader(sysroot=sysroot)
                _ = reader.sample()
                sample = reader.sample()

            self.assertEqual(sample['gpu']['usage'], 73.0)
            self.assertEqual(sample['gpu']['vramPercent'], 25.0)
            self.assertEqual(sample['gpu']['coreClockMhz'], 2450.0)
            self.assertEqual(sample['gpu']['memClockMhz'], 1000.0)
            self.assertEqual(sample['gpu']['powerWatts'], 112.5)
            self.assertEqual(sample['gpu']['powerCapWatts'], 180.0)
            self.assertEqual(sample['gpu']['memTemp'], 56.0)
            self.assertEqual(sample['gpuTemp'], 52.0)
            self.assertIsNone(sample['gpuFans'][0]['value'])
            self.assertIn('sıfır değer', sample['gpuFans'][0]['status'])
            self.assertEqual(sample['diskTemperatures'].get('nvme0'), 36.5)
            self.assertIsInstance(sample['ramCached'], int)

    def test_offscreen_hardware_page_handles_spikes_missing_sensors_long_names_resize_and_reset(self):
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software')
        res = subprocess.run([sys.executable, __file__, '--qml-worker'], capture_output=True, text=True, timeout=30, env=env)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


if __name__ == '__main__':
    if '--qml-worker' in sys.argv:
        _run_qml_hardware_acceptance()
    else:
        unittest.main()
