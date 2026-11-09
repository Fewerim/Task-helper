"""Run both locally with installed dependencies and in the test Docker image."""
import contextlib
import hashlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import task_helper as app

ROOT = Path(__file__).resolve().parents[1]

class PDFIntegration(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.tasks = self.root / 'tasks'
        self.tasks.mkdir()
        for name in ('ready.md', 'draft.md'):
            (self.tasks / name).write_bytes((ROOT / 'testdata/tasks' / name).read_bytes())
        self.out = self.root / 'output'

    def run_command(self, *args):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return app.main([*args, '--tasks-dir', str(self.tasks), '--out-dir', str(self.out)])

    def test_real_pdf_export_and_source_integrity(self):
        path = self.tasks / 'ready.md'
        before = hashlib.sha256(path.read_bytes()).digest()
        self.assertEqual(self.run_command('pdf', '--file', str(path)), 0)
        content = (self.out / 'ready.pdf').read_bytes()
        self.assertTrue(content.startswith(b'%PDF-'))
        self.assertGreater(len(content), 1000)
        self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), before)

    def test_batch_exports_only_ready(self):
        self.assertEqual(self.run_command('pdf-ready'), 0)
        self.assertTrue((self.out / 'ready.pdf').is_file())
        self.assertFalse((self.out / 'draft.pdf').exists())
        self.assertEqual(self.run_command('pdf', '--file', str(self.tasks / 'draft.md')), 1)
        self.assertFalse((self.out / 'draft.pdf').exists())

    def test_failed_render_preserves_previous_pdf_and_cleans_temp(self):
        self.out.mkdir()
        target = self.out / 'ready.pdf'
        target.write_bytes(b'previous-pdf')
        with patch('weasyprint.HTML.write_pdf', side_effect=RuntimeError('render failed')):
            self.assertEqual(self.run_command('pdf', '--file', str(self.tasks / 'ready.md')), 1)
        self.assertEqual(target.read_bytes(), b'previous-pdf')
        self.assertEqual(list(self.out.iterdir()), [target])

    def test_missing_style_is_reported_without_overwrite(self):
        self.out.mkdir()
        target = self.out / 'ready.pdf'
        target.write_bytes(b'previous-pdf')
        with patch.object(app, 'STYLE_PATH', self.root / 'missing.css'):
            self.assertEqual(self.run_command('pdf', '--file', str(self.tasks / 'ready.md')), 1)
        self.assertEqual(target.read_bytes(), b'previous-pdf')

    def test_template_is_present_and_remains_a_draft(self):
        template = ROOT / 'templates/task.md'
        self.assertGreater(template.stat().st_size, 100)
        doc = app.inspect(template)
        self.assertEqual(doc.status, app.DRAFT)
        self.assertTrue(doc.errors)  # Unfilled template must not pass as a finished task.

    def test_missing_directory_is_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(app.main(['check', '--tasks-dir', str(self.root / 'missing')]), 1)

if __name__ == '__main__':
    unittest.main()
