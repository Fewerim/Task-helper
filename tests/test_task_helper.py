import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import quote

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

    def run_check(self, *args):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = app.main(['check', '--tasks-dir', str(self.path.parent), *args])
        return code, stdout.getvalue(), stderr.getvalue()

    def test_valid_ready(self):
        self.assertEqual(self.doc().errors, [])

    def test_valid_draft(self):
        doc = self.doc(BASE.replace(app.READY, app.DRAFT))
        self.assertEqual(doc.errors, [])
        self.assertEqual(doc.status, app.DRAFT)

    def test_transferred_and_closed_tasks_without_assignee(self):
        for status in ('Передана', 'Закрыта'):
            with self.subTest(status=status):
                text = BASE.replace(app.READY, status).replace('Исполнитель: Ответственный\n\n', '')
                self.assertEqual(self.doc(text).errors, [])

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

    def test_batch_checks_drafts_and_reports_errors(self):
        self.doc(BASE.replace(app.READY, app.DRAFT))
        invalid = self.path.parent / 'bad.md'
        invalid.write_text(BASE.replace(app.READY, 'Неизвестно'), encoding='utf-8')
        code, stdout, stderr = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn(f'{self.path.resolve()} ({app.DRAFT})', stdout)
        self.assertIn(str(invalid.resolve()), stderr)

    def test_batch_checks_subdirectories(self):
        self.doc()
        nested = self.path.parent / 'nested'
        nested.mkdir()
        nested_task = nested / 'task.md'
        nested_task.write_text(BASE, encoding='utf-8')
        code, stdout, stderr = self.run_check()
        self.assertEqual(code, 0)
        self.assertIn(str(self.path.resolve()), stdout)
        self.assertIn(str(nested_task.resolve()), stdout)
        self.assertEqual(stderr, '')

    def test_empty_directory(self):
        code, stdout, stderr = self.run_check()
        self.assertEqual(code, 0)
        self.assertIn('нет Markdown-задач', stdout)
        self.assertEqual(stderr, '')

    def test_validation_never_modifies_markdown(self):
        self.doc()
        before = self.path.read_bytes()
        code, _, stderr = self.run_check('--file', str(self.path))
        self.assertEqual(code, 0, stderr)
        self.assertEqual(self.path.read_bytes(), before)


class TaskCreation(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.projects = self.root / 'projects'
        self.projects.mkdir()
        self.project = self.projects / 'catalog.md'
        self.tasks = self.root / 'tasks'
        self.body = BASE.split('\n\n', 1)[1].replace('Исполнитель: Ответственный\n\n', '')

    def create(self, *args, body=None, assignee='Никита Глушко'):
        if assignee is not None:
            args = (*args, '--assignee', assignee)
        with contextlib.chdir(self.root), patch('sys.stdin', io.StringIO(self.body if body is None else body)):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return app.main(['create', '--tasks-dir', str(self.tasks), *args])

    def test_project_and_user_title_are_required(self):
        self.project.write_text('# Каталог\n', encoding='utf-8')
        for args in ([], ['--title', 'Карточка'], ['--project', 'missing', '--title', 'Карточка'],
                     ['--project', 'catalog'], ['--project', 'catalog', '--title', '../Карточка']):
            with self.subTest(args=args):
                self.assertEqual(self.create(*args), 1)
                self.assertFalse(self.tasks.exists())

    def test_task_uses_project_card_and_link_from_project_folder(self):
        directory = self.projects / 'catalog'
        docs = directory / 'docs'
        docs.mkdir(parents=True)
        card = directory / 'project.md'
        card.write_text('# Каталог\n', encoding='utf-8')

        self.assertEqual(self.create('--project', 'catalog', '--title', 'Карточка'), 0)

        task = self.tasks / 'catalog' / 'Карточка.md'
        self.assertEqual(app.inspect(task).errors, [])
        link = quote('../../tasks/catalog/Карточка.md')
        self.assertIn(f'[Постановка]({link})', card.read_text(encoding='utf-8'))
        self.assertFalse(self.project.exists())
        self.assertEqual(list(docs.iterdir()), [])

    def test_task_creation_rejects_two_cards_for_one_project(self):
        self.project.write_text('# Старый каталог\n', encoding='utf-8')
        card = self.projects / 'catalog' / 'project.md'
        card.parent.mkdir()
        card.write_text('# Новый каталог\n', encoding='utf-8')

        self.assertEqual(self.create('--project', 'catalog', '--title', 'Карточка'), 1)
        self.assertFalse(self.tasks.exists())
        self.assertEqual(self.project.read_text(encoding='utf-8'), '# Старый каталог\n')
        self.assertEqual(card.read_text(encoding='utf-8'), '# Новый каталог\n')

    def test_numbered_title_uses_existing_project_directory(self):
        self.project.write_text('# Каталог\n\ntask_number_required: true\n', encoding='utf-8')
        directory = self.tasks / 'team' / 'catalog'
        directory.mkdir(parents=True)
        args = ['--project', 'catalog', '--title', 'Проверить карточку']
        self.assertEqual(self.create(*args), 1)
        self.assertEqual(self.create(*args, '--number', 'не указан'), 1)
        self.assertEqual(list(directory.iterdir()), [])
        self.assertEqual(self.create(*args, '--number', 'APP-42'), 0)
        path = directory / 'APP-42 — Проверить карточку.md'
        text = path.read_text(encoding='utf-8')
        self.assertIn('# APP-42 — Проверить карточку\n\nПроект: Каталог', text)
        self.assertNotIn('Исполнитель:', text)
        project_text = self.project.read_text(encoding='utf-8')
        self.assertIn('| Номер | Задача | Исполнитель | Постановка |', project_text)
        self.assertIn('| APP-42 | Проверить карточку | Никита Глушко | [Постановка](', project_text)
        self.assertNotIn('| ID |', project_text)
        self.assertNotIn('Никита Глушко', text)
        self.assertEqual(app.inspect(path).errors, [])
        self.assertEqual(self.create(*args, '--number', 'APP-42'), 0)
        self.assertEqual(self.project.read_text(encoding='utf-8'), project_text)
        self.assertEqual(self.create('--project', 'catalog', '--title', 'Другая задача', '--number', 'APP-42'), 1)
        self.assertEqual(self.create(*args, '--number', 'APP-42', body=self.body + '\nДополнение.'), 1)
        self.assertEqual(path.read_text(encoding='utf-8'), text)
        self.assertEqual(list(directory.iterdir()), [path])

    def test_false_and_legacy_modes_save_plain_title(self):
        args = ['--project', 'catalog']
        self.project.write_text('# Каталог\n\ntask_number_required: false\n', encoding='utf-8')
        self.assertEqual(self.create(*args, '--title', 'Карточка', '--number', '7'), 1)
        self.assertEqual(self.create(*args, '--title', 'Карточка'), 0)
        self.project.write_text('# Каталог\n', encoding='utf-8')
        self.assertEqual(self.create(*args, '--title', 'Страница'), 0)
        self.assertEqual({path.name for path in (self.tasks / 'catalog').iterdir()}, {'Карточка.md', 'Страница.md'})

    def test_invalid_body_leaves_no_file(self):
        self.project.write_text('# Каталог\n', encoding='utf-8')
        args = ['--project', 'catalog', '--title', 'Карточка']
        self.assertEqual(self.create(*args, body=''), 1)
        self.assertEqual(self.create(*args, body=self.body.replace(app.READY, 'Закрыто')), 1)
        self.assertFalse(self.tasks.exists())

    def test_assignee_is_required_in_project_only(self):
        original = '# Каталог\n'
        self.project.write_text(original, encoding='utf-8')
        args = ['--project', 'catalog', '--title', 'Карточка']
        self.assertEqual(self.create(*args, assignee=None), 1)
        self.assertEqual(self.create(*args, body='Исполнитель: Никита Глушко\n\n' + self.body), 1)
        self.assertFalse(self.tasks.exists())
        self.assertEqual(self.project.read_text(encoding='utf-8'), original)
        self.assertEqual(self.create(*args), 0)
        self.assertNotIn('Никита Глушко', (self.tasks / 'catalog' / 'Карточка.md').read_text(encoding='utf-8'))
        self.assertIn('### запланировано\n\n| ID | Задача | Исполнитель | Постановка |',
                      self.project.read_text(encoding='utf-8'))

    def test_register_preserves_legacy_rows_and_updates_status(self):
        header = '| ID | Задача | Исполнитель | Роль | Постановка |\n| --- | --- | --- | --- | --- |\n'
        other = '| 12 | Показать карточку | Анна Смирнова | Аналитик | — |\n'
        existing = '| 3 | Согласовать карточку | — | Разработчик | — |\n'
        self.project.write_text('# Каталог\n\n## Задачи\n\n### запланировано\n\n' + header + other + existing
                                + '\n## Будущие планы\n\n- Добавить поиск.\n', encoding='utf-8')
        args = ['--project', 'catalog', '--title', 'Согласовать карточку']
        self.assertEqual(self.create(*args, body=self.body.replace(app.READY, 'Передана')), 0)
        self.assertEqual(self.create('--project', 'catalog', '--title', 'Закончить карточку',
                                     body=self.body.replace(app.READY, 'Закрыта')), 0)
        updated = self.project.read_text(encoding='utf-8')
        self.assertIn(other, updated)
        self.assertNotIn(existing, updated)
        self.assertIn('### передана\n\n', updated)
        self.assertIn('| 3 | Согласовать карточку | Никита Глушко | Разработчик | [Постановка](', updated)
        self.assertEqual(updated.count('| 3 |'), 1)
        self.assertIn('### закрыта\n\n| ID | Задача | Исполнитель | Постановка |', updated)
        self.assertIn('| 13 | Закончить карточку | Никита Глушко | [Постановка](', updated)
        self.assertTrue(updated.endswith('## Будущие планы\n\n- Добавить поиск.\n'))

    def test_project_write_error_rolls_back_task_file(self):
        original = '# Каталог\n'
        self.project.write_text(original, encoding='utf-8')
        args = ['--project', 'catalog', '--title', 'Карточка']
        with patch.object(app.os, 'replace', side_effect=OSError('Не удалось записать проект.')):
            self.assertEqual(self.create(*args), 1)
        self.assertEqual(self.project.read_text(encoding='utf-8'), original)
        self.assertFalse((self.tasks / 'catalog' / 'Карточка.md').exists())

if __name__ == '__main__':
    unittest.main()
