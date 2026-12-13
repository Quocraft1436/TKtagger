from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from libs.file_ops import load_folder_images, save_all_images, save_tags, populate_folder_tree, _write_tags, load_tags
from libs.file_formats import SUPPORTED_FORMATS
from libs.history_manager import HistoryManager


class DatasetSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name) / "dataset"
        self.folder.mkdir()
        self.caption = self.folder / 'sample.txt'
        self.caption.write_text('original, tag', encoding='utf-8')
        (self.folder / 'sample.png').write_bytes(b'original image bytes')
        self.ext = patch('libs.file_ops._get_tag_extension', return_value='txt')
        self.ext.start()
        self.addCleanup(self.ext.stop)

    def images(self):
        return load_folder_images(str(self.folder))

    def assert_no_backup_metadata(self):
        self.assertEqual(list(self.folder.parent.rglob('manifest.json')), [])

    def test_save_writes_captions_without_backup_or_manifest(self):
        (self.folder / 'second.png').write_bytes(b'image2')
        images = self.images()
        for img in images:
            img.update(tags=['updated'], modified=True)
        self.assertEqual(save_all_images(images), 2)
        self.assertTrue(all(not img['modified'] for img in images))
        self.assertEqual(self.caption.read_text(encoding='utf-8'), 'updated')
        self.assertEqual(save_all_images(images), 0)
        self.assert_no_backup_metadata()

    def test_atomic_failure_preserves_original_and_modified_flag(self):
        images = self.images()
        images[0].update(tags=['changed'], modified=True)
        with patch('libs.file_ops.os.replace', side_effect=OSError('replace failed')):
            with self.assertRaises(OSError):
                save_all_images(images)
        self.assertEqual(self.caption.read_text(), 'original, tag')
        self.assertTrue(images[0]['modified'])
        self.assertEqual({p.name for p in self.folder.iterdir()},
                         {'sample.png', 'sample.txt'})

    def test_custom_extension_and_unicode(self):
        with patch('libs.file_ops._get_tag_extension', return_value='cap'):
            self.assertTrue(save_tags(str(self.caption), ['tiếng Việt', 'ảnh']))
            self.assertEqual(self.images()[0]['tags'], ['tiếng Việt', 'ảnh'])
        self.assertEqual(self.caption.read_text(), 'original, tag')

    def test_image_extensions_cannot_overwrite_images_even_from_old_settings(self):
        for suffix in SUPPORTED_FORMATS:
            image = self.folder / ('sample' + suffix)
            image.write_bytes(b'original image bytes')
            for ext in (suffix[1:], suffix, suffix.upper(), ' ' + suffix.upper() + ' '):
                with self.subTest(ext=ext), patch('libs.file_ops._get_tag_extension', return_value=ext):
                    self.assertFalse(save_tags(str(self.caption), ['new tag']))
                    images = [dict(txt_path=str(self.caption), tags=['new tag'], modified=True)]
                    with self.assertRaises(ValueError):
                        save_all_images(images)
                    self.assertTrue(images[0]['modified'])
                    self.assertEqual(image.read_bytes(), b'original image bytes')
                    self.assert_no_backup_metadata()

    def test_low_level_writer_rejects_image_target(self):
        for suffix in SUPPORTED_FORMATS:
            image = self.folder / ('direct' + suffix.upper())
            image.write_bytes(b'keep image')
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                _write_tags(image, ['new tag'])
            self.assertEqual(image.read_bytes(), b'keep image')

    def test_reading_cannot_treat_an_image_as_a_caption(self):
        for ext in ('png', '.PNG', 'avif', '.WEBP'):
            with self.subTest(ext=ext):
                with self.assertRaises(ValueError):
                    load_tags(str(self.caption), extension=ext)
                with self.assertRaises(ValueError):
                    load_folder_images(str(self.folder), extension=ext)

    def test_caption_extension_is_normalized_for_read_and_write(self):
        with patch('libs.file_ops._get_tag_extension', return_value=' .CAP '):
            self.assertTrue(save_tags(str(self.caption), ['caption tag']))
            self.assertEqual(load_tags(str(self.caption)), ['caption tag'])
        self.assertEqual(self.caption.with_suffix('.cap').read_text(), 'caption tag')

    def test_folder_loading_recognizes_all_shared_image_extensions(self):
        for suffix in SUPPORTED_FORMATS:
            (self.folder / ('other' + suffix.upper())).write_bytes(b'image')
        names = {image['filename'] for image in self.images()}
        self.assertTrue({('other' + suffix.upper()) for suffix in SUPPORTED_FORMATS} <= names)

    def test_symlink_target_is_not_overwritten(self):
        target = self.folder / 'real.txt'
        target.write_text('keep')
        link = self.folder / 'link.txt'
        link.symlink_to(target)
        self.assertFalse(save_tags(str(link), ['changed']))
        self.assertEqual(target.read_text(), 'keep')

    def test_undo_redo_does_not_write_disk(self):
        images = self.images()
        history = HistoryManager()
        before = history.snapshot_tags(images)
        images[0].update(tags=['edited'], modified=True)
        history.push('edit', before, images)
        history.undo(images)
        self.assertEqual(images[0]['tags'], ['original', 'tag'])
        history.redo(images)
        self.assertEqual(images[0]['tags'], ['edited'])
        self.assertEqual(self.caption.read_text(), 'original, tag')


if __name__ == '__main__':
    unittest.main()
