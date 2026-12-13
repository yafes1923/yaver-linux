"""Deterministic regression suite: never opens personal audio models or accounts."""
import argparse,os,sys,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tests'),str(ROOT)]
# Fixtures must not inherit a group-writable mask; keep test data private.
os.umask(0o077)
p=argparse.ArgumentParser();p.add_argument('modules',nargs='*');args=p.parse_args()
os.environ['PYTHONPATH']=str(ROOT/'src')
with patch('yaver_linux.audio.conversation.discover_models',return_value={}), \
     patch('yaver_linux.audio.pocket.assets',side_effect=ValueError('Test fixture: personal cache disabled')):
 suite=(unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromName(name) for name in args.modules)
        if args.modules else unittest.defaultTestLoader.discover(str(ROOT/'tests')))
 result=unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(not result.wasSuccessful())
