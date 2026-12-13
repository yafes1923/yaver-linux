import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from yaver_linux.actions.recovery import *
from yaver_linux.actions.catalog import make_plan,execution_check
from yaver_linux.security import Mode

class RecoveryPlanTests(unittest.TestCase):
 def setUp(self):self.mounts=[Mount('/','/dev/nvme0n1p2','btrfs','root'),Mount('/home','/dev/nvme0n1p2','btrfs','home'),Mount('/boot','/dev/nvme0n1p1','vfat','efi')]
 def test_separate_fat32_boot_and_home_are_not_claimed_in_root_snapshot(self):
  plan=restore_preflight(8,{3,8},self.mounts)
  self.assertFalse(plan['allowed_to_execute']);self.assertIn('siyah ekran',str(plan['warnings']));self.assertIn('/home ayrı',str(plan['warnings']))
 def test_invalid_zero_snapshot_and_unknown_or_non_btrfs_targets_rejected(self):
  for identity in (0,9,'8'):
   with self.assertRaises(PolicyError):restore_preflight(identity,{3,8},self.mounts)
  with self.assertRaises(PolicyError):restore_preflight(8,{8},[Mount('/','/dev/sda','ext4','x')])
 def test_explicit_disk_identity_required_no_default_target(self):
  inventory=[{'path':'/dev/nvme0n1p1','identity':'259:1'}]
  plan=disk_plan('mount','/dev/nvme0n1p1',inventory,'/mnt/test');self.assertFalse(plan['allowed_to_execute'])
  for target in ('/dev/sda','/dev/nvme0n1p1;id','../dev/sda'):
   with self.assertRaises(PolicyError):disk_plan('format',target,inventory)
  with self.assertRaises(PolicyError):disk_plan('mount','/dev/nvme0n1p1',inventory,'/boot')
 def test_root_cannot_enable_any_disk_snapshot_or_service_change(self):
  for action,params in [('disk.format',{'device':'/dev/sda'}),('disk.partition',{'device':'/dev/sda'}),('snapshot.create',{'config':'root'}),('snapshot.restore',{'snapshot':'8'}),('service.stop',{'unit':'example.service','scope':'system'})]:
   plan=make_plan(action,params,Mode.ROOT)
   with self.assertRaises(PolicyError):execution_check(plan,Mode.ROOT)
