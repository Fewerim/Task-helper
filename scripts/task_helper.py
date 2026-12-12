#!/usr/bin/env python3
"""Create and validate Markdown tasks without model calls."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import quote, unquote, urlsplit

try:
    from markdown_it import MarkdownIt
except ImportError:
    raise SystemExit('Не установлены зависимости. Выполните make setup.')

READY = 'Готово к передаче'
DRAFT = 'Черновик'
STATUSES = (DRAFT, READY, 'Передана', 'Закрыта')
WORK_STATUSES = {DRAFT: 'запланировано', READY: 'запланировано', 'Передана': 'передана', 'Закрыта': 'закрыта'}
OLD_WORK_STATUSES = {'в работе': 'передана', 'завершено': 'закрыта'}
REQUIRED = ('Контекст', 'Цель', 'Ожидаемый результат', 'Требования', 'Критерии приёмки')
MD = MarkdownIt('commonmark', {'html': False}).enable('table')
PLACEHOLDER = re.compile(r'\[(?:Действие|Название задачи|Название проекта|Установленная|Исходное|Зачем|Что конкретно|Подтверждённое|Следующее|Проверяемое|Следующий|Согласованные|Известные|Указанные|Явно|Существенное|Черновик /)[^\]\n]*\]|\b(?:TODO|TBD|FIXME)\b')

@dataclass
class Document:
    status: str | None
    errors: list[str]


@dataclass
class TaskTable:
    status: str
    end: int
    columns: list[str]
    rows: list[tuple[int, dict[str, str]]]


def inspect(path: Path) -> Document:
    try:
        source = path.read_text(encoding='utf-8-sig')
    except (OSError, UnicodeError) as exc:
        return Document(None, [f'{path}: не удалось прочитать UTF-8 Markdown: {exc}'])
    return inspect_text(path, source)


def inspect_text(path: Path, source: str, *, creating: bool = False) -> Document:
    # Ignore comments while preserving line positions for diagnostics.
    clean = re.sub(r'<!--.*?-->', lambda m: '\n' * m[0].count('\n'), source, flags=re.S)
    tokens = MD.parse(clean)
    errors = []
    def issue(line, message):
        errors.append(f'{path}:{line}: {message}')
    headings = []
    first_section = len(clean.splitlines()) + 1
    for i, token in enumerate(tokens):
        if token.type == 'heading_open' and token.level == 0:
            line = token.map[0] + 1
            title = tokens[i + 1].content.strip()
            headings.append((token.tag, title, line, token.map[1]))
            if token.tag == 'h2':
                first_section = min(first_section, line)
    titles = [h for h in headings if h[0] == 'h1']
    if len(titles) != 1:
        issue(1, 'нужен ровно один заголовок задачи первого уровня (#).')
    sections = {}
    lines = clean.splitlines()
    for idx, (tag, title, line, end) in enumerate(headings):
        if tag != 'h2':
            continue
        boundary = next((h[2] - 1 for h in headings[idx + 1:] if h[0] in ('h1', 'h2')), len(lines))
        body = '\n'.join(lines[end:boundary]).strip()
        if title in sections:
            issue(line, f'раздел «{title}» повторяется.')
        sections[title] = (line, body)
    for name in REQUIRED:
        if name not in sections:
            issue(1, f'отсутствует раздел «{name}».')
        elif not re.sub(r'[\s*\-\[\]0-9.)]+', '', sections[name][1]):
            issue(sections[name][0], f'раздел «{name}» пуст.')
    statuses = []
    for i, token in enumerate(tokens):
        if token.type == 'paragraph_open' and token.level == 0 and token.map[0] + 1 < first_section:
            inline = tokens[i + 1]
            for offset, line in enumerate(inline.content.splitlines()):
                value = line.strip()
                if creating and re.match(r'(?:\*\*|__)?(?:Исполнитель|Роль)(?:\*\*|__)?\s*:', value):
                    issue(token.map[0] + offset + 1, 'исполнителя указывают в списке проекта через --assignee.')
                match = re.fullmatch(r'Статус:\s*(.*)', value)
                if match:
                    statuses.append((token.map[0] + offset + 1, match[1].strip()))
    status = statuses[0][1] if len(statuses) == 1 else None
    if not status:
        issue(1, 'нужно одно непустое поле «Статус: ...» перед первым разделом.')
    elif status not in STATUSES:
        issue(statuses[0][0], f'неизвестный статус «{status}». Допустимы: {", ".join(STATUSES)}.')
    for token in tokens:
        if token.type != 'inline':
            continue
        line = token.map[0] + 1 if token.map else 1
        if PLACEHOLDER.search(token.content):
            issue(line, 'остался заполнитель шаблона или TODO/TBD/FIXME.')
        for child in token.children or []:
            if child.type not in ('link_open', 'image'):
                continue
            target = child.attrGet('href' if child.type == 'link_open' else 'src') or ''
            parsed = urlsplit(target)
            if parsed.scheme or parsed.netloc or not parsed.path:
                continue
            local = path.parent / unquote(parsed.path)
            if not local.exists():
                issue(line, f'не найден локальный источник: {target}')
    if status in STATUSES and status != DRAFT:
        for title, (line, body) in sections.items():
            if title.startswith('Открытые вопросы') and body.rstrip('.').strip().casefold() not in ('', 'нет', 'отсутствуют'):
                issue(line, 'у задачи остались открытые вопросы.')
    return Document(status, errors)


def valid_name(name: str | None) -> bool:
    return bool(name and name == name.strip() and name not in ('.', '..')
                and not re.search(r'[/\\\x00-\x1f\x7f]', name))


def project_task_tables(source: str) -> tuple[list[TaskTable], dict[str, int], int, bool]:
    tokens = MD.parse(source)
    headings = [(i, token.tag, tokens[i + 1].content.strip(), token.map[0])
                for i, token in enumerate(tokens) if token.type == 'heading_open' and token.level == 0]
    tasks = [(i, line) for i, tag, title, line in headings if tag == 'h2' and title == 'Задачи']
    if len(tasks) > 1:
        raise ValueError('В проекте несколько разделов «Задачи».')
    line_count = len(source.splitlines())
    if not tasks:
        end = next((line for _, tag, title, line in headings if tag == 'h2' and title == 'Будущие планы'), line_count)
        return [], {}, end, False

    start, _ = tasks[0]
    stop, end = next(((i, line) for i, tag, _, line in headings if i > start and tag in ('h1', 'h2')),
                     (len(tokens), line_count))
    status_headings = [(line, title.casefold()) for i, tag, title, line in headings if start < i < stop and tag == 'h3']
    status_ends = {title: next_line for (line, title), (next_line, _) in
                   zip(status_headings, status_headings[1:] + [(end, '')])}
    tables = []
    for i in range(start + 1, stop):
        token = tokens[i]
        if token.type != 'table_open' or token.level != 0:
            continue
        status = next((title for line, title in reversed(status_headings) if line < token.map[0]), '')
        if status not in (*WORK_STATUSES.values(), *OLD_WORK_STATUSES, 'отложено'):
            continue
        columns = []
        rows = []
        for row in tokens[i + 1:stop]:
            if row.type == 'table_close':
                break
            if row.type == 'tr_open':
                cells = []
                row_line = row.map[0]
            elif row.type == 'inline':
                cells.append(row.content)
            elif row.type == 'tr_close':
                if not columns:
                    columns = cells
                else:
                    rows.append((row_line, dict(zip(columns, cells))))
        if (len(columns) != len(set(columns)) or not {'Задача', 'Постановка'}.issubset(columns)
                or not {'ID', 'Номер'}.intersection(columns)):
            raise ValueError(f'Неподдерживаемые столбцы таблицы задач в строке {token.map[0] + 1}.')
        tables.append(TaskTable(status, token.map[1], columns, rows))
    return tables, status_ends, end, True


def update_task_list(source: str, title: str, number: str | None, assignee: str,
                     status: str, link: str) -> str:
    tables, status_ends, tasks_end, has_tasks = project_task_tables(source)
    lines = source.splitlines()
    key = 'Номер' if number else 'ID'
    matches = [(table, line, row) for table in tables for line, row in table.rows
               if (row.get(key) == number if number else key in row and row['Задача'] == title)]
    if len(matches) > 1:
        raise ValueError('В списке проекта несколько задач с таким номером или названием.')
    target_status = status
    row_line = None
    if matches:
        table, row_line, row = matches[0]
        if row['Задача'] != title or row['Постановка'] not in ('', '—', '-', link):
            raise ValueError('В списке проекта этот номер или название уже используется другой задачей.')
        if status == 'запланировано':
            target_status = table.status
        elif OLD_WORK_STATUSES.get(table.status) == status:
            target_status = table.status
    else:
        highest_id = max((int(row['ID']) for table in tables for _, row in table.rows
                          if row.get('ID', '').isdigit()), default=0)
        row = {key: number or str(highest_id + 1), 'Задача': title}
    row.update({'Исполнитель': assignee, 'Постановка': link})

    required_columns = {key, 'Исполнитель'} | {column for column, value in row.items() if value not in ('', '—', '-')}
    if row_line is not None:
        table = matches[0][0]
        if table.status == target_status and required_columns.issubset(table.columns):
            lines[row_line] = format_task_row([row[column] for column in table.columns])
            return '\n'.join(lines) + '\n'

    target = next((table for table in tables if table.status == target_status
                   and required_columns.issubset(table.columns)), None)
    if target:
        index = target.end
        added = [format_task_row([row.get(column, '—') for column in target.columns])]
    else:
        index = status_ends.get(target_status, tasks_end)
        columns = [key, 'Задача', 'Исполнитель']
        columns.extend(column for column in row if column not in (*columns, 'Постановка'))
        columns.append('Постановка')
        added = []
        if not has_tasks:
            added.extend(['## Задачи', ''])
        if target_status not in status_ends:
            added.extend([f'### {target_status}', ''])
        added.extend([format_task_row(columns), format_task_row(['---'] * len(columns)),
                      format_task_row([row.get(column, '—') for column in columns]), ''])
        if index and lines[index - 1].strip():
            added.insert(0, '')
    lines[index:index] = added
    if row_line is not None:
        del lines[row_line + (len(added) if index <= row_line else 0)]
    return '\n'.join(lines) + '\n'


def format_task_row(cells: list[str]) -> str:
    return '| ' + ' | '.join(cell.replace('|', r'\|') for cell in cells) + ' |'


def create_task(project: str | None, title: str | None, number: str | None,
                assignee: str | None, root: Path) -> tuple[Path, Path]:
    if not valid_name(project):
        raise ValueError('Укажите существующий проект из projects/ в параметре --project.')
    if not valid_name(title) or PLACEHOLDER.search(title):
        raise ValueError('Укажите полученное от пользователя название без разделителей пути в --title.')
    if not assignee or assignee.strip() in ('', '—', '-') or re.search(r'[\x00-\x1f\x7f]', assignee) or PLACEHOLDER.search(assignee):
        raise ValueError('Уточните у пользователя, кому назначить задачу, и передайте ответ в --assignee.')
    projects = Path('projects')
    project_directory = projects / project
    candidates = [projects / f'{project}.md']
    if not project_directory.is_symlink():
        candidates.append(project_directory / 'project.md')
    project_files = [path for path in candidates if path.is_file() and not path.is_symlink()]
    if not project_files:
        raise ValueError(f'Проект «{project}» не найден в {projects}/. Уточните проект у пользователя.')
    if len(project_files) > 1:
        raise ValueError(f'Найдено несколько карточек проекта «{project}»: {", ".join(map(str, project_files))}.')
    project_file = project_files[0]
    body = sys.stdin.read().lstrip('\n')
    lock = os.open(project_file.parent, os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        task_file = save_project_task(project_file, project, title, number, assignee.strip(), root, body)
        return task_file, project_file
    finally:
        os.close(lock)


def save_project_task(project_file: Path, project: str, title: str, number: str | None,
                      assignee: str, root: Path, body: str) -> Path:
    original_project = project_file.read_bytes()
    project_text = original_project.decode('utf-8-sig').replace('\r\n', '\n')
    heading = re.match(r'# ([^\n]+)', project_text)
    if not heading or not heading[1].strip() or PLACEHOLDER.search(heading[1]):
        raise ValueError(f'У проекта {project_file} отсутствует название.')
    header = re.split(r'^## ', project_text, maxsplit=1, flags=re.M)[0]
    flags = re.findall(r'^task_number_required:[ \t]*(.*)$', header, flags=re.M)
    if flags not in ([], ['true'], ['false']):
        raise ValueError(f'{project_file}: задайте task_number_required один раз как true или false.')
    if flags == ['true']:
        if not number or not re.fullmatch(r'#?\d+|[A-Za-z][A-Za-z0-9_]*-\d+', number):
            raise ValueError('Укажите номер из трекера в --number, например 203690 или PROJ-203690.')
        number = number.removeprefix('#')
    elif number is not None:
        raise ValueError(f'{project_file}: для этого проекта название сохраняется без номера.')
    display_title = f'{number} — {title}' if number else title
    _, heading_text, _ = MD.parse(f'# {display_title}\n')
    if heading_text.content != display_title:
        raise ValueError('Название должно читаться целиком в заголовке Markdown.')

    existing = [path for path in root.rglob('*') if path.name == project and path.is_dir()]
    if len(existing) > 1:
        raise ValueError(f'В {root} несколько папок проекта {project}. Уточните, какая должна использоваться.')
    directory = (existing[0] if existing else root / project).resolve()
    if not directory.is_relative_to(root):
        raise ValueError('Папка проекта должна находиться внутри папки задач.')
    destination = directory / f'{display_title}.md'
    text = f'# {display_title}\n\nПроект: {heading[1].strip()}\n\n{body.rstrip()}\n'
    doc = inspect_text(destination, text, creating=True)
    if doc.errors:
        raise ValueError('\n'.join(doc.errors))
    href = quote(os.path.relpath(destination, project_file.parent.resolve()))
    updated_project = update_task_list(project_text, title, number, assignee, WORK_STATUSES[doc.status],
                                       f'[Постановка]({href})')
    exists = destination.exists() or destination.is_symlink()
    if exists and (destination.is_symlink() or not destination.is_file() or destination.read_text(encoding='utf-8') != text):
        raise ValueError(f'Файл уже существует: {destination}')
    if exists and updated_project == project_text:
        return destination
    if b'\r\n' in original_project:
        updated_project = updated_project.replace('\n', '\r\n')
    if original_project.startswith(b'\xef\xbb\xbf'):
        updated_project = '\ufeff' + updated_project
    directory.mkdir(parents=True, exist_ok=True)
    with ExitStack() as cleanup:
        project_temp = stage_markdown(cleanup, project_file, updated_project)
        os.chmod(project_temp, project_file.stat().st_mode & 0o777)
        if not exists:
            task_temp = stage_markdown(cleanup, destination, text)
            os.link(task_temp, destination)
        try:
            if project_file.read_bytes() != original_project:
                raise OSError('Файл проекта изменился во время сохранения. Повторите создание с актуальными данными.')
            os.replace(project_temp, project_file)
        except OSError:
            if not exists:
                destination.unlink()
            raise
    return destination


def stage_markdown(cleanup: ExitStack, path: Path, text: str) -> Path:
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        cleanup.callback(temporary.unlink, missing_ok=True)
        file.write(text)
    return temporary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('help', 'check', 'create'), nargs='?', default='help')
    parser.add_argument('--file', default=os.environ.get('FILE') or None)
    parser.add_argument('--tasks-dir', default=os.environ.get('TASKS_DIR') or 'tasks')
    parser.add_argument('--project', help='имя папки в projects/ или имя прежней карточки без .md')
    parser.add_argument('--title', help='краткое название задачи, полученное от пользователя')
    parser.add_argument('--number', help='номер задачи во внешнем трекере')
    parser.add_argument('--assignee', help='исполнитель для списка задач проекта')
    args = parser.parse_args(argv)
    if args.command == 'help':
        parser.print_help()
        return 0
    root = Path(args.tasks_dir).resolve()
    if args.command == 'create':
        try:
            path, project_file = create_task(args.project, args.title, args.number, args.assignee, root)
        except FileExistsError as exc:
            print(f'Файл уже существует: {exc.filename2 or exc.filename}', file=sys.stderr)
            return 1
        except (ValueError, OSError) as exc:
            print(exc, file=sys.stderr)
            return 1
        print(f'Сохранена задача: {path}. Обновлён список проекта {project_file}.')
        return 0
    if not args.file and not root.is_dir():
        print(f'{root}: папка задач не найдена.', file=sys.stderr)
        return 1
    paths = [Path(args.file).resolve()] if args.file else sorted(root.rglob('*.md'))
    if not paths:
        print(f'В {root} нет Markdown-задач. Ничего не изменено.')
        return 0
    failed = False
    for path in paths:
        if path.suffix.lower() != '.md':
            print(f'{path}: ожидается файл .md', file=sys.stderr)
            failed = True
            continue
        doc = inspect(path)
        if doc.errors:
            print('\n'.join(doc.errors), file=sys.stderr)
            failed = True
            continue
        print(f'Структура проверена: {path} ({doc.status}). Содержание и одобрение проверяет пользователь.')
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
