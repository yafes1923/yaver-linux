"""Deterministic regression suite: never opens personal audio models or accounts."""
import argparse,os,sys,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tests'),str(ROOT)]
# Fixtures must not inherit a group-writable mask; keep test data private.
os.umask(0o077)
p=argparse.ArgumentParser();p.add_argument('modules',nargs='*');args=p.parse_args()
os.environ['PYTHONPATH']=str(ROOT/'src')
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
os.environ['YAVER_NO_DESKTOP_SIDE_EFFECTS']='1'
os.environ['YAVER_DESKTOP_SIDE_EFFECTS']='0'
os.environ.pop('DISPLAY',None)
os.environ.pop('WAYLAND_DISPLAY',None)
# Kişisel Pocket/HF önbelleği okunmaz: gerçek pocket.assets boş geçici önbelleğe bakar ve kendi
# üretim hata iletisini (Piper yedeği) verir; işlevi sahtelemek bu iletiyi doğrulayan testi bozuyordu.
import tempfile
_hf_cache=tempfile.TemporaryDirectory(prefix='yaver-test-hf-')
os.environ['HF_HUB_CACHE']=_hf_cache.name;os.environ['HF_HOME']=_hf_cache.name
with patch('yaver_linux.audio.conversation.discover_models',return_value={}):
 suite=(unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromName(name) for name in args.modules)
        if args.modules else unittest.defaultTestLoader.discover(str(ROOT/'tests')))
 result=unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(not result.wasSuccessful())
