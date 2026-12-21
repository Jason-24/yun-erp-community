"""Collect runtime licenses from the same environment that builds the Windows app."""
from importlib import metadata
from pathlib import Path
import re
import sys

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


ROOT = Path(__file__).resolve().parents[1]


def runtime_distributions():
    pending = [Requirement(line.strip()) for line in (ROOT / 'backend/requirements.txt').read_text('utf8').splitlines()
               if line.strip() and not line.lstrip().startswith('#')]
    visited = set()
    result = {}
    while pending:
        req = pending.pop()
        name = canonicalize_name(req.name)
        key = (name, frozenset(req.extras))
        if key in visited:
            continue
        visited.add(key)
        dist = result[name] = metadata.distribution(name)
        for dep in map(Requirement, dist.requires or []):
            if dep.marker is None or any(dep.marker.evaluate({'extra': x}) for x in ('', *req.extras)):
                pending.append(dep)
    # PyInstaller's bootloader is shipped inside the executable.
    result['pyinstaller'] = metadata.distribution('pyinstaller')
    return result


def package_license(name, dist):
    parts = []
    for entry in sorted(dist.files or [], key=str):
        if not entry.parts[0].endswith('.dist-info'):
            continue
        if re.match(r'^(?:licen[cs]e|copying|authors|notice)(?:[._-]|$)', entry.name, re.I):
            parts.append(entry.locate().read_text('utf-8-sig').strip())
    if not parts and name == 'flask-cors' and dist.version == '6.0.5':
        parts.append((ROOT / 'scripts/licenses/flask-cors-6.0.5.txt').read_text('utf8').strip())
    if not parts:
        raise RuntimeError(f'Missing license for {name} {dist.version}')
    return '\n\n'.join(parts)


def write_notices(app):
    base = Path(sys.base_prefix)
    python_license = next((base / f for f in ('LICENSE.txt', 'LICENSE_PYTHON.txt') if (base / f).is_file()), None)
    if python_license is None:
        raise RuntimeError('Missing Python runtime license')
    web = ROOT / 'frontend-next/dist/THIRD_PARTY_NOTICES.txt'
    sections = [web.read_text('utf8').strip(), 'Python runtime\n\n' + python_license.read_text('utf-8-sig')]
    for name, dist in sorted(runtime_distributions().items()):
        sections.append(f'{name} {dist.version}\n\n' + package_license(name, dist))
    sections.append((ROOT / 'extension/THIRD_PARTY_NOTICES.txt').read_text('utf8'))
    (app / 'THIRD_PARTY_NOTICES.txt').write_text(
        ('\n\n' + '-' * 72 + '\n\n').join(sections), encoding='utf8', newline='\n')
