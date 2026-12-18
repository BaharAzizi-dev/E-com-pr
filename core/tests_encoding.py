"""Encoding hygiene: no UTF-8 BOM and no mojibake in tracked text files."""
import importlib.util
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

SCRIPT = Path(settings.BASE_DIR) / 'scripts' / 'check_encoding.py'


def load_checker():
    spec = importlib.util.spec_from_file_location('check_encoding', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class EncodingHygieneTests(SimpleTestCase):
    def test_all_project_text_files_have_no_bom_or_mojibake(self):
        checker = load_checker()
        problems = checker.find_encoding_problems(Path(settings.BASE_DIR))
        self.assertEqual(problems, [])

    def test_checker_detects_bom_and_mojibake(self):
        checker = load_checker()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'bom.py').write_bytes(
                b'\xef\xbb\xbf' + 'خوب'.encode()
            )
            (root / 'mojibake.html').write_text(
                '\u00d8\u00b3\u00d9\u0084\u00d8\u00a7\u00d9\u0085',
                encoding='utf-8',
            )
            (root / 'clean.md').write_text('متن سالم', encoding='utf-8')
            problems = checker.find_encoding_problems(root)
        joined = '\n'.join(problems)
        self.assertIn('bom.py: UTF-8 BOM', joined)
        self.assertIn('mojibake.html: mojibake', joined)
        self.assertNotIn('clean.md', joined)
