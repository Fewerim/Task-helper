import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import task_helper as app

BASE = '''# Тестовый документ

Статус: Готово к передаче

Исполнитель: Ответственный

## Контекст
Исходные сведения.

## Цель
Получить согласованный результат.

## Ожидаемый результат
Результат в согласованном виде.

## Требования
1. Выполнить согласованное действие.

## Критерии приёмки
- [ ] Результат доступен для проверки.
'''

class TaskChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'tasks' / 'task.md'
        self.path.parent.mkdir()

    def doc(self, text=BASE):
        self.path.write_text(text, encoding='utf-8')
        return app.inspect(self.path)

    def run_cli(self, command):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return app.main(command + ['--tasks-dir', str(self.path.parent), '--out-dir', str(self.root / 'out')])

    def test_valid_ready(self):
        self.assertEqual(self.doc().errors, [])

    def test_draft_valid_but_not_exportable(self):
        doc = self.doc(BASE.replace(app.READY, app.DRAFT))
        self.assertEqual(doc.errors, [])
        with self.assertRaises(ValueError):
            app.export_pdf(doc, self.root / 'result.pdf')
        self.assertFalse((self.root / 'result.pdf').exists())

    def test_missing_unknown_duplicate_status(self):
        for text in [BASE.replace('Статус: Готово к передаче', ''), BASE.replace(app.READY, 'Готово'), BASE.replace('Исполнитель:', 'Статус: Черновик\n\nИсполнитель:')]:
            with self.subTest(text=text):
                self.assertTrue(self.doc(text).errors)

    def test_status_in_code_quote_or_comment_is_not_metadata(self):
        for replacement in ['```\nСтатус: Готово к передаче\n```', '> Статус: Готово к передаче', '<!-- Статус: Готово к передаче -->']:
            self.assertIsNone(self.doc(BASE.replace('Статус: Готово к передаче', replacement)).status)

    def test_missing_empty_sections(self):
        for text in [BASE.replace('## Цель', '## Другая секция'), BASE.replace('Получить согласованный результат.', '')]:
            self.assertTrue(self.doc(text).errors)

    def test_duplicate_section(self):
        self.assertTrue(self.doc(BASE + '\n## Цель\nДругая цель.').errors)

    def test_placeholder(self):
        self.assertTrue(self.doc(BASE.replace('Исходные сведения.', '[Исходное положение, проблема.]')).errors)

    def test_open_questions(self):
        text = BASE + '\n## Открытые вопросы\n1. Как подтвердить результат?\n'
        self.assertTrue(self.doc(text).errors)
        self.assertFalse(self.doc(text.replace(app.READY, app.DRAFT)).errors)
        self.assertFalse(self.doc(BASE + '\n## Открытые вопросы\nНет.').errors)

    def test_relative_reference_links(self):
        text = BASE + '\n[Материал][ref]\n\n[ref]: ../source.txt\n'
        self.assertTrue(self.doc(text).errors)
        (self.root / 'source.txt').write_text('Context')
        self.assertFalse(self.doc(text).errors)

    def test_batch_skips_drafts_and_handles_errors(self):
        self.doc(BASE.replace(app.READY, app.DRAFT))
        (self.path.parent / 'bad.md').write_text(BASE.replace(app.READY, 'Неизвестно'))
        with patch.object(app, 'export_pdf') as export:
            self.assertEqual(self.run_cli(['pdf-ready']), 1)
            export.assert_not_called()

    def test_batch_preserves_subdirectories(self):
        self.doc()
        nested = self.path.parent / 'nested'
        nested.mkdir()
        (nested / 'task.md').write_text(BASE)
        with patch.object(app, 'export_pdf') as export:
            self.assertEqual(self.run_cli(['pdf-ready']), 0)
            self.assertEqual({call.args[1].relative_to(self.root / 'out').as_posix() for call in export.call_args_list}, {'task.pdf', 'nested/task.pdf'})

    def test_pdf_requires_explicit_file(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            app.main(['pdf'])

    def test_empty_directory_no_exports(self):
        with patch.object(app, 'export_pdf') as export:
            self.assertEqual(self.run_cli(['pdf-ready']), 0)
            export.assert_not_called()

    def test_validation_never_modifies_markdown(self):
        self.doc()
        before = self.path.read_bytes()
        self.run_cli(['check'])
        self.assertEqual(self.path.read_bytes(), before)

if __name__ == '__main__':
    unittest.main()
