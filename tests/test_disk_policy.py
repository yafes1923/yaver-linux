import sys,tempfile,unittest,subprocess
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import Mock
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src'),str(Path(__file__).parent)]
from yaver_linux.actions.disks import disk_report,btrfs_devices
from yaver_linux.actions.catalog import CATALOG,recognize,execution_check,make_plan,Approvals
from yaver_linux.security import Mode,PolicyError
from yaver_linux.controller import Controller
from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QTest

class DiskPolicyTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
 def report(self,mounts,ids=None):
  return disk_report(mounts,usage=lambda p:N(total=100*2**30,used=26*2**30,free=74*2**30,percent=26),statvfs=lambda p:N(f_fsid=hash(p)),stat=lambda p:N(st_dev=hash(p)),btrfs_ids=ids or {})
 def test_btrfs_subvolumes_with_different_fsid_merge_but_other_device_does_not(self):
  mounts=[N(mountpoint=p,device=d,fstype='btrfs') for p,d in [('/','/dev/nvme0n1p2'),('/home','/dev/nvme0n1p2'),('/data','/dev/sda1')]]
  r=self.report(mounts);self.assertEqual(len(r['disks']),2);self.assertEqual(r['disks'][0]['mountpoints'],['/','/home'])
  self.assertEqual(r['disks'][0]['totalGiB'],100);self.assertIn('26',r['spoken_text']);self.assertEqual(r['spoken_text'].count('.'),1)
 def test_btrfs_multidevice_same_uuid_merges_and_missing_mount_is_visible(self):
  mounts=[N(mountpoint=p,device=d,fstype='btrfs') for p,d in [('/','/dev/sda1'),('/home','/dev/sdb1')]]
  self.assertEqual(len(self.report(mounts,{'/dev/sda1':'uuid','/dev/sdb1':'uuid'})['disks']),1)
  with self.assertRaises(PolicyError):disk_report(mounts,statvfs=Mock(side_effect=PermissionError()),btrfs_ids={})
 def test_equal_size_different_filesystems_are_not_merged(self):
  mounts=[N(mountpoint='/',device='/dev/sda1',fstype='ext4'),N(mountpoint='/data',device='/dev/sda2',fstype='ext4')]
  self.assertEqual(len(self.report(mounts)['disks']),2)
 def test_read_policy_all_modes_and_advice_effects_still_blocked(self):
  for mode in Mode:
   for action,(_,risk,params,enabled,*_) in CATALOG.items():
    if risk==0 and not params:execution_check(make_plan(action,{},mode),mode)
  for action,params in [('desktop.open',{'app':'steam'}),('package.install',{'package':'steam'}),('snapshot.restore',{'snapshot':'3'}),('power.schedule',{'minutes':'30'})]:
   plan=make_plan(action,params,Mode.ADVICE)
   with self.assertRaises(PolicyError):execution_check(plan,Mode.ADVICE)
   with self.assertRaises(PolicyError):Approvals().issue(plan,Mode.ADVICE)
 def test_steam_variants_and_injection_are_closed_actions(self):
  for text in ["Steam'i aç",'Steami aç','Steam uygulamasını aç',"Steam'i başlat", "Steam'i çalıştır",'STEAMİ AÇ!!!','  Steam’i aç.  ']:
   from yaver_linux.actions.desktop import query_forms
   action,params=recognize(text);self.assertEqual(action,'desktop.open');self.assertIn('steam',query_forms(params['app']))
  for text in ["Steam'i aç; id",'steami aç && reboot',"1. Steam'i aç",'steamx aç']:
   self.assertNotEqual(recognize(text),('desktop.open',{'app':'steam'}))
 def test_real_worker_attaches_one_capacity_per_fs_in_every_mode(self):
  for mode in Mode:
   with tempfile.TemporaryDirectory() as tmp:
    b=Controller(Path(tmp),auto_connect=False);b.preferences.values['spokenReplies']=False;b.setMode(mode.value)
    try:
     self.assertTrue(b.sendMessage('Disk kullanımımı göster'))
     for _ in range(300):
      if not b.busy:break
      QTest.qWait(10)
     self.assertFalse(b.busy);cards=b.messages[-1]['disks'];self.assertTrue(cards)
     self.assertEqual(sum('/' in c['mountpoints'] for c in cards),1)
     self.assertTrue(b.messages[-1]['spokenText']);self.assertFalse(b.actions.desktopAllowed)
    finally:b.close()
 def test_real_disk_qml_progress_and_collapsible_details(self):
  root=Path(__file__).resolve().parents[1]
  result=subprocess.run([sys.executable,str(root/'tests/fixtures/disk_ui.py')],cwd=root,capture_output=True,text=True,timeout=12)
  self.assertEqual(result.returncode,0,result.stdout+result.stderr);self.assertEqual(result.stderr,'')
