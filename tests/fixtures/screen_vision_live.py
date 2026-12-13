"""Compatibility entry point for the real monitor acceptance driver.

The former window/per-frame workflow is archived in .dev/screen-single-2026-11-09.
The production control now requests a monitor and always analyzes on questions.
"""
import runpy
from pathlib import Path
runpy.run_path(str(Path(__file__).with_name('screen_monitor_live.py')),run_name='__main__')
