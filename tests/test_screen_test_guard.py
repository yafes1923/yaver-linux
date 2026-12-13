import unittest
from PySide6.QtGui import QImage,QColor,QPainter
from fixtures.screen_test_guard import inspect_pattern

class MonitorGuardTests(unittest.TestCase):
 def scene(self):
  image=QImage(640,360,QImage.Format.Format_RGB32);image.fill(QColor(20,34,56))
  painter=QPainter(image)
  for i,color in enumerate(((17,213,94),(242,42,176),(37,98,231))):painter.fillRect(100+i*80,80,75,45,QColor(*color))
  painter.end();return image
 def test_controlled_fullscreen_scene_allows_small_application_chrome(self):
  image=self.scene();p=QPainter(image);p.fillRect(0,0,640,12,QColor(80,80,80));p.end()
  self.assertTrue(inspect_pattern(image,True)[0])
 def test_markers_without_owned_fullscreen_cannot_authorize_upload(self):
  self.assertFalse(inspect_pattern(self.scene(),False)[0])
 def test_expected_antialiased_text_is_part_of_controlled_palette(self):
  image=self.scene();p=QPainter(image);p.fillRect(0,0,640,20,QColor(138,145,156));p.end()
  self.assertTrue(inspect_pattern(image,True)[0])
 def test_uncontrolled_overlay_or_missing_markers_blocks_upload(self):
  image=self.scene();p=QPainter(image);p.fillRect(380,0,260,360,QColor(120,40,80));p.end()
  self.assertFalse(inspect_pattern(image,True)[0])
  blank=QImage(640,360,QImage.Format.Format_RGB32);blank.fill(QColor(20,34,56))
  self.assertFalse(inspect_pattern(blank,True)[0])
