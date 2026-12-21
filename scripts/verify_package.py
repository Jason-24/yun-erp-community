"""Check a portable Yun-ERP ZIP and its adjacent SHA-256 file without extracting it."""
# Modified by Yun-ERP maintainers to validate bundled notices.
import argparse
import hashlib
from pathlib import Path
import zipfile


REQUIRED = {
    'THIRD_PARTY_NOTICES.txt', 'extension/THIRD_PARTY_NOTICES.txt',
    '_internal/frontend-next/dist/THIRD_PARTY_NOTICES.txt',
    'YunERP.exe', 'Start-Demo.cmd', 'Start-ERP.cmd', 'LICENSE', 'NOTICE',
    'README.md', 'SECURITY.md', 'docs/upgrade.md', 'extension/manifest.json',
    '_internal/schema.sql', '_internal/templates/rich_editor.html',
    '_internal/frontend-next/dist/index.html',
}


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def check_contents(archive):
    with zipfile.ZipFile(archive) as package:
        files = set()
        for entry in package.infolist():
            name = entry.filename
            parts = name.rstrip('/').split('/')
            if (parts[0] != 'YunERP' or any(p in ('', '.', '..') for p in parts)
                    or '\\' in name or ':' in name):
                raise ValueError(f'Unexpected package path: {name}')
            if entry.is_dir():
                continue
            leaf = parts[-1].lower()
            if (leaf == '.env' or leaf.startswith('.env.') or leaf == '.secret_key'
                    or leaf.endswith(('.db', '.db-wal', '.db-shm', '.db-journal', '.sqlite',
                                      '.sqlite3', '.key', '.bak', '.err', '.log'))):
                raise ValueError(f'Unexpected runtime file: {name}')
            if entry.file_size:
                files.add(name)
        missing = sorted(f for f in REQUIRED if 'YunERP/' + f not in files)
        if missing:
            raise ValueError('Missing or empty files: ' + ', '.join(missing))
        for name, markers in (
            ('THIRD_PARTY_NOTICES.txt', ('Python runtime', 'pyinstaller ', 'flask-cors ')),
            ('extension/THIRD_PARTY_NOTICES.txt', ('Lucide', 'Cole Bemis')),
            ('_internal/frontend-next/dist/THIRD_PARTY_NOTICES.txt',
             ('vue@', 'element-plus@', 'vue-router@', 'pinia@', 'Permission is hereby granted')),
        ):
            text = package.read('YunERP/' + name).decode('utf8')
            if not all(marker in text for marker in markers):
                raise ValueError(f'Incomplete notices in {name}')
        corrupt = package.testzip()
        if corrupt:
            raise ValueError(f'Invalid ZIP entry: {corrupt}')


def write_checksum(archive):
    check_contents(archive)
    path = archive.with_suffix('.zip.sha256')
    path.write_text(f'{sha256(archive)}  {archive.name}\n', encoding='utf-8', newline='\n')
    return path


def verify(archive):
    expected = archive.with_suffix('.zip.sha256').read_text(encoding='utf-8')
    actual = sha256(archive)
    if expected.splitlines() != [f'{actual}  {archive.name}']:
        raise ValueError('SHA-256 or filename mismatch')
    check_contents(archive)
    return actual


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    args = parser.parse_args()
    try:
        print(f'OK  {verify(args.archive)}  {args.archive.name}')
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError) as exc:
        parser.exit(1, f'Package verification failed: {exc}\n')
