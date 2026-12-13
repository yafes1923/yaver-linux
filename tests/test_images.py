from pathlib import Path
import sys,unittest
from unittest.mock import Mock
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src'),str(Path(__file__).parent)]
from PySide6.QtCore import QCoreApplication,QBuffer,QIODevice
from PySide6.QtGui import QImage,QColor
from yaver_linux.network.image_worker import raster,load_image
from yaver_linux.network.images import ImageService
from test_voice import FakeJob

class ImageTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls): cls.app=QCoreApplication.instance() or QCoreApplication([])
 def png(self,width=2,height=2):
  image=QImage(width,height,QImage.Format.Format_RGB32);image.fill(QColor('cyan'))
  out=QBuffer();out.open(QIODevice.OpenModeFlag.WriteOnly);image.save(out,'PNG');return bytes(out.data())
 def test_valid_raster_becomes_bounded_local_jpeg_without_remote_loader(self):
  value=raster(self.png(),'image/png');self.assertTrue(value.startswith('data:image/jpeg;base64,'));self.assertLess(len(value),700000)
 def test_svg_html_oversize_and_corrupt_files_fail_closed(self):
  for raw,mime in ((b'<svg/>','image/svg+xml'),(b'<html/>','text/html'),(b'a'*1000001,'image/png'),(b'broken','image/png')):
   with self.assertRaises(ValueError):raster(raw,mime)
 def test_pixel_dimensions_checked_before_decoding_full_image(self):
  with self.assertRaisesRegex(ValueError,'piksel'):raster(self.png(4097,1),'image/png')
 def test_private_literal_and_redirect_never_reach_another_host(self):
  fetch=Mock()
  with self.assertRaises(ValueError):load_image('https://127.0.0.1/private',fetch)
  fetch.assert_not_called();fetch.return_value=(302,{'location':'https://private.example.org/'},b'')
  with self.assertRaises(ValueError):load_image('https://images.example.org/image.png',fetch)
  self.assertEqual(fetch.call_count,1)
 def test_image_queue_deduplicates_and_caches_errors_as_placeholders(self):
  worker=FakeJob();service=ImageService(worker=worker);events=[];service.ready.connect(lambda *args:events.append(args))
  try:
   url='https://images.example.org/image.png'
   self.assertEqual(service.resolve(url),{});self.assertEqual(service.resolve(url),{});self.assertEqual(len(worker.requests),1)
   worker.failed.emit('remote private error');self.assertEqual(len(events),1)
   result=service.resolve(url);self.assertIn('error',result);self.assertNotIn('private',str(result));self.assertEqual(len(worker.requests),1)
  finally:service.close()
 def test_image_service_never_forwards_remote_url_as_qml_image_source(self):
  worker=FakeJob();service=ImageService(worker=worker)
  try:
   url='https://images.example.org/image.png';service.resolve(url)
   worker.result.emit({'url':url,'data':'https://another.example.org/tracking.png'})
   self.assertIn('error',service.resolve(url))
  finally:service.close()
 def test_cancel_clears_queue_and_late_result_is_ignored(self):
  worker=FakeJob();service=ImageService(worker=worker);events=[];service.ready.connect(lambda *args:events.append(args))
  service.resolve('https://images.example.org/image.png');service.close()
  worker.result.emit({'url':'https://images.example.org/image.png','data':'data:image/jpeg;base64,aaa'})
  self.assertFalse(events);self.assertFalse(service.cache);self.assertFalse(service.queue)
