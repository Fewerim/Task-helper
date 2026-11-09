#!/usr/bin/env python3
"""Validate Markdown tasks and export ready tasks without model calls."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import html
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import unquote, urlsplit

try:
    from markdown_it import MarkdownIt
except ImportError:
    raise SystemExit('Не установлены зависимости. Выполните make setup.')

READY = 'Готово к передаче'
DRAFT = 'Черновик'
REQUIRED = ('Контекст', 'Цель', 'Ожидаемый результат', 'Требования', 'Критерии приёмки')
MD = MarkdownIt('commonmark', {'html': False}).enable('table')
PLACEHOLDER = re.compile(r'\[(?:Действие|Установленная|Исходное|Зачем|Что конкретно|Подтверждённое|Следующее|Проверяемое|Следующий|Согласованные|Известные|Указанные|Явно|Существенное|Черновик /)[^\]\n]*\]|\b(?:TODO|TBD|FIXME)\b')

@dataclass
class Document:
    path: Path
    text: str
    status: str | None
    errors: list[str]


def inspect(path: Path) -> Document:
    try:
        source = path.read_text(encoding='utf-8-sig')
    except (OSError, UnicodeError) as exc:
        return Document(path, '', None, [f'{path}: не удалось прочитать UTF-8 Markdown: {exc}'])
    # Ignore comments for validation and export; preserve line positions for diagnostics.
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
    metadata = {'Статус': [], 'Исполнитель': []}
    for i, token in enumerate(tokens):
        if token.type == 'paragraph_open' and token.level == 0 and token.map[0] + 1 < first_section:
            inline = tokens[i + 1]
            for offset, line in enumerate(inline.content.splitlines()):
                for label in metadata:
                    match = re.fullmatch(re.escape(label) + r':\s*(.*)', line.strip())
                    if match:
                        metadata[label].append((token.map[0] + offset + 1, match[1].strip()))
    for label, values in metadata.items():
        if len(values) != 1 or not values[0][1]:
            issue(1, f'нужно одно непустое поле «{label}: ...» перед первым разделом.')
    values = metadata['Статус']
    status = values[0][1] if len(values) == 1 else None
    if status is not None and status not in (READY, DRAFT):
        issue(values[0][0], f'неизвестный статус «{status}». Допустимы: {DRAFT}; {READY}.')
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
    if status == READY:
        for title, (line, body) in sections.items():
            if title.startswith('Открытые вопросы') and body.rstrip('.').strip().casefold() not in ('', 'нет', 'отсутствуют'):
                issue(line, 'у готовой задачи остались открытые вопросы.')
    return Document(path, clean, status, errors)


STYLE_PATH = Path(__file__).resolve().parents[1] / 'styles' / 'obsidian.css'


def export_pdf(doc: Document, destination: Path):
    if doc.errors:
        raise ValueError('\n'.join(doc.errors))
    if doc.status != READY:
        raise ValueError(f'{doc.path}: экспорт разрешён только для статуса «{READY}».')
    tokens = MD.parse(doc.text)
    if any(c.type == 'image' for t in tokens for c in (t.children or [])):
        raise ValueError(f'{doc.path}: экспорт изображений пока не поддерживается. Используйте ссылки на материалы.')
    from weasyprint import HTML
    css = STYLE_PATH.read_text(encoding='utf-8')
    body = MD.render(doc.text)
    body = re.sub(r'(<li>(?:\s*<p>)?)\[([ xX])\]\s*', lambda m: m[1] + '<span class="box' + (' checked' if m[2].lower() == 'x' else '') + '"></span> ', body)
    page_html = f'<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>{html.escape(doc.path.stem)}</title><style>{css}</style></head><body><main class="markdown-preview-view">{body}</main></body></html>'
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(suffix='.pdf', dir=destination.parent)
    os.close(fd)
    temp = Path(name)
    try:
        def no_resources(url, *args, **kwargs):
            raise ValueError('Загрузка внешних ресурсов отключена: ' + url)
        HTML(string=page_html, url_fetcher=no_resources).write_pdf(str(temp))
        temp.replace(destination)
    finally:
        temp.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('help', 'check', 'pdf', 'pdf-ready'), nargs='?', default='help')
    parser.add_argument('--file', default=os.environ.get('FILE') or None)
    parser.add_argument('--tasks-dir', default=os.environ.get('TASKS_DIR') or 'tasks')
    parser.add_argument('--out-dir', default=os.environ.get('OUT_DIR') or 'output')
    args = parser.parse_args(argv)
    if args.command == 'help':
        parser.print_help()
        return 0
    root, output = Path(args.tasks_dir).resolve(), Path(args.out_dir).resolve()
    if args.command == 'pdf' and not args.file:
        parser.error('укажите FILE: make pdf FILE=tasks/name.md')
    if args.command == 'pdf-ready' and args.file:
        parser.error('pdf-ready обрабатывает папку задач; для одного FILE используйте pdf.')
    if not args.file and not root.is_dir():
        print(f'{root}: папка задач не найдена.', file=sys.stderr)
        return 1
    paths = [Path(args.file).resolve()] if args.file else sorted(root.rglob('*.md'))
    if not paths:
        print(f'В {root} нет Markdown-задач. Ничего не изменено.')
        return 0
    failed = exported = skipped = 0
    for path in paths:
        if path.suffix.lower() != '.md':
            print(f'{path}: ожидается файл .md', file=sys.stderr)
            failed += 1
            continue
        doc = inspect(path)
        if args.command == 'pdf-ready' and doc.status == DRAFT:
            print(f'Пропущен черновик: {path}')
            skipped += 1
            continue
        if doc.errors:
            print('\n'.join(doc.errors), file=sys.stderr)
            failed += 1
            continue
        if args.command == 'check':
            print(f'Структура проверена: {path} ({doc.status}). Содержание и одобрение проверяет пользователь.')
            continue
        try:
            relative = path.relative_to(root) if path.is_relative_to(root) else Path(path.name)
            destination = output / relative.with_suffix('.pdf')
            export_pdf(doc, destination)
            print(f'PDF: {destination}')
            exported += 1
        except Exception as exc:
            print(f'{path}: {exc}', file=sys.stderr)
            failed += 1
    if args.command != 'check':
        print(f'Создано PDF: {exported}; пропущено черновиков: {skipped}; ошибок: {failed}.')
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
