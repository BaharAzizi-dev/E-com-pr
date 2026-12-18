"""Fail if tracked text files contain a UTF-8 BOM or mojibake.

Run ``.venv\\Scripts\\python.exe scripts/check_encoding.py``. Scans every
``.py``, ``.html``, ``.md`` and ``.sql`` file in the repository (skipping
virtualenvs, caches, uploads and .git) as strict UTF-8.
"""
import sys
from pathlib import Path

SUFFIXES = {'.py', '.html', '.md', '.sql'}
SKIP_DIRS = {
    '.git', '.venv', 'venv', '__pycache__', '.pytest_cache', '.ruff_cache',
    'private_uploads', '_test_private_uploads', 'node_modules', 'backups',
}
# Common signatures of Persian/UTF-8 text decoded as Windows-1252/Latin-1.
MOJIBAKE_MARKERS = (
    '\u00d8', '\u00d9', '\u00da', '\u00db', '\u00dc', '\u00c3', '\u00c2',
    '\u00e2\u20ac', '\u00ef\u00bb\u00bf', '\u00c3\u02dc', '\u00c3\u2122',
)


def iter_text_files(root):
    root = Path(root)
    for path in sorted(root.rglob('*')):
        if not path.is_file() or path.suffix.lower() not in SUFFIXES:
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        yield path


def find_encoding_problems(root):
    problems = []
    for path in iter_text_files(root):
        data = path.read_bytes()
        rel = path.relative_to(Path(root)).as_posix()
        if data.startswith(b'\xef\xbb\xbf'):
            problems.append(f'{rel}: UTF-8 BOM')
            data = data[3:]
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError as exc:
            problems.append(f'{rel}: not valid UTF-8 ({exc})')
            continue
        found = [marker for marker in MOJIBAKE_MARKERS if marker in text]
        if found:
            problems.append(f'{rel}: mojibake marker(s): {", ".join(found)}')
    return problems


def main(root='.'):
    root = Path(root)
    problems = find_encoding_problems(root)
    if problems:
        for problem in problems:
            print(problem)
        print(f'FAIL: {len(problems)} encoding problem(s)')
        return 1
    count = sum(1 for _ in iter_text_files(root))
    print(f'OK: {count} tracked text files have no BOM or mojibake')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else '.'))
