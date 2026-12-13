"""Production Wayland startup/idle resource probe; no account or network."""
import sys,time,json,psutil,os,tempfile
os.environ.setdefault('YAVER_SKIP_SETUP_WIZARD','1')  # simulate an installed user; wizard has its own tests
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src'))
from yaver_linux import app as production
from yaver_linux.controller import Controller
from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
start=time.monotonic();samples=[];pids=set();backend=None;app=None
out=ROOT/os.environ.get('YAVER_AUDIT_OUTPUT','.dev/project-audit-2026-11-10/idle.json')
assert out.resolve().is_relative_to(ROOT)
shot=QTimer.singleShot
profile=tempfile.TemporaryDirectory(prefix='jarvis-reference-idle-')
os.environ['XDG_DATA_HOME']=str(Path(profile.name)/'data')
report={}
def sample():
 rss=cpu=0;count=0
 for p in [psutil.Process(),*psutil.Process().children(recursive=True)]:
  try:
   pids.add(p.pid);rss+=p.memory_info().rss;t=p.cpu_times();cpu+=t.user+t.system;count+=1
  except psutil.Error:pass
 samples.append(dict(seconds=round(time.monotonic()-start,3),rss_sum_mb=round(rss/1048576,2),cpu_seconds=cpu,processes=count))
def attach():
 global app
 app=QGuiApplication.instance();report.update(platform=app.platformName(),window_ready_seconds=round(time.monotonic()-start,3),windows=len(app.topLevelWindows()))
 timer=QTimer(backend);timer.timeout.connect(sample);timer.start(1000);sample()
def observe(*a,**kw):
 global backend
 backend=Controller(*a,**kw);backend.preferences.values['orbPaused']=os.environ.get('YAVER_AUDIT_PAUSED')=='1';shot(300,attach);return backend
sys.argv=[sys.argv[0],'--smoke-test']
run=production._run
with patch('yaver_linux.controller.Controller',side_effect=observe),patch('yaver_linux.app._run',side_effect=lambda args,project,runtime:run(args,project,Path(profile.name))),patch.object(QTimer,'singleShot',side_effect=lambda ms,cb:shot(20000 if ms==4000 else ms,cb)):
 code=production.main()
time.sleep(1)
report.update(exit_code=code,samples=samples,cleanup_closed=backend._closed,remaining_owned_children=[p for p in pids-{psutil.Process().pid} if psutil.pid_exists(p)])
report['profile']='temporary';profile.cleanup()
out.write_text(json.dumps(report,indent=2))
raise SystemExit(code)
