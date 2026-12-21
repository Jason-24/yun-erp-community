"""Validate the exact source blobs of a local Git tree before publication."""
import argparse
import io
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def git(*args, data=None):
    return subprocess.check_output(['git', *args], cwd=ROOT, input=data)


def check(tree, *, require_docs=True):
    errors = []
    entries = git('ls-tree', '-rz', tree).split(b'\0')
    objects = [(row.split()[2], row.split(b'\t', 1)[1].decode()) for row in entries if row]
    stream = io.BytesIO(git('cat-file', '--batch', data=b''.join(oid + b'\n' for oid, _ in objects)))
    paths = {path for _, path in objects}
    required = {'LICENSE', 'NOTICE', 'SECURITY.md', 'CONTRIBUTING.md', 'README.md',
                'backend/services/publish_service.py', 'backend/services/publish/__init__.py',
                'backend/app.py', 'backend/templates/rich_editor.html', 'scripts/setup.py'}
    required.update(f'backend/services/publish/{name}.py' for name in (
        '_compat', 'attributes', 'images', 'payload', 'post_publish', 'rich_content', 'sku',
    ))
    if require_docs:
        errors.extend(f'{path}: missing' for path in sorted(required - paths))
    for oid, path in objects:
        header = stream.readline().split()
        if header[:2] != [oid, b'blob']:
            raise RuntimeError(f'{path}: unexpected Git object')
        data = stream.read(int(header[2]))
        if stream.read(1) != b'\n':
            raise RuntimeError(f'{path}: incomplete Git object')
        if re.search(r'(^|/)(\.env(?!\.example$)(?:\..*)?|\.secret_key|[^/]+\.(db(-wal|-shm)?|bak|log|pem|key))$', path):
            errors.append(f'{path}: private or generated file')
        if path.startswith(('maozi-plugin-', 'backend/_startup.', 'backend/utils/RichContent/',
                            'backend/data/demo/', 'backend/data/uploads/', 'backend/data/gallery/')):
            errors.append(f'{path}: excluded asset')
        if path.startswith('backend/data/') and not path.endswith('.py'):
            errors.append(f'{path}: unexpected runtime data')
        if path.endswith('.py'):
            try:
                compile(data, path, 'exec')
            except (SyntaxError, ValueError) as exc:
                errors.append(f'{path}: {exc}')
        elif not path.endswith(('.webp', '.png', '.jpg')) and b'\0' in data:
            errors.append(f'{path}: unexpected binary')
        if re.search(rb'(?<![\w-])(?:gh[pousr]_[a-zA-Z0-9]{30,}|github_pat_[\w]{30,}|sk-[a-zA-Z0-9_-]{25,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)', data):
            errors.append(f'{path}: possible credential')
    print(f'{tree}: {len(objects)} files, {len(errors)} issues')
    for error in errors:
        print(error)
    return not errors


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--index', action='store_true', help='check staged files instead of HEAD')
    parser.add_argument('--history', action='store_true', help='check every reachable commit across local refs')
    args = parser.parse_args()
    if args.index and args.history:
        parser.error('choose either --history or --index')
    if not (ROOT / '.git').exists():
        parser.error('请在独立的 Git 工作目录中运行，不能用父目录的历史代替本项目')
    revisions = (git('rev-list', '--all').decode().splitlines() if args.history else
                 [git('write-tree').decode().strip() if args.index else 'HEAD'])
    if args.index:
        ignored = git('ls-files', '-ci', '--exclude-per-directory=.gitignore', '-z')
        for path in ignored.decode().split('\0'):
            if path:
                print(f'{path}: tracked despite repository ignore rules')
        if ignored:
            sys.exit(1)
    results = [check(rev, require_docs=not args.history) for rev in revisions]
    sys.exit(0 if results and all(results) else 1)
