"""SQLite online snapshot and isolated restore. Never open a restored DB as an application."""
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import threading
import uuid
from zipfile import ZipFile, ZIP_DEFLATED, BadZipFile

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

import db
from config import Config

_lock = threading.Lock()
_pattern = re.compile(r'yun-[0-9]{8}-[0-9]{6}-[a-f0-9]{12}\.(zip|yun)')
_block = 1024 * 1024


def directory():
    path = Path(db.DB_PATH).parent.resolve() / 'backups'
    if path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
        raise ValueError('备份目录不能是链接')
    path.mkdir(mode=0o700, exist_ok=True)
    return path


def describe(path):
    stat = path.stat()
    return {'name': path.name, 'size': stat.st_size, 'encrypted': path.suffix == '.yun',
            'at': datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat()}


def archives():
    return [describe(p) for p in sorted(directory().iterdir(), reverse=True)
            if _pattern.fullmatch(p.name) and p.is_file() and not p.is_symlink()]


def _crypt(source, target, password, encrypt):
    """Stream an authenticated archive. Decrypted data stays private until tag verification."""
    if not isinstance(password, str) or not 10 <= len(password) <= 256:
        raise ValueError('备份密码需为 10 至 256 个字符')
    with source.open('rb') as src, target.open('xb') as dst:
        if encrypt:
            salt, nonce = os.urandom(16), os.urandom(12)
            dst.write(b'YUN1' + salt + nonce)
            mode = modes.GCM(nonce)
        else:
            if src.read(4) != b'YUN1' or source.stat().st_size < 49:
                raise ValueError('无效的加密备份')
            salt, nonce, tag = src.read(16), src.read(12), src.read(16)
            mode = modes.GCM(nonce, tag)
        key = Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode())
        cipher = Cipher(algorithms.AES(key), mode)
        ctx = cipher.encryptor() if encrypt else cipher.decryptor()
        if encrypt:
            dst.write(bytes(16))
        for chunk in iter(lambda: src.read(_block), b''):
            dst.write(ctx.update(chunk))
        dst.write(ctx.finalize())
        if encrypt:
            dst.seek(32)
            dst.write(ctx.tag)


def _counts(path):
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as conn:
        conn.execute('PRAGMA trusted_schema=OFF')
        if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('数据库完整性检查失败')
        return {table: conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                for table in ('stores', 'products', 'accounts', 'seller_postings')}


def create_backup(password=''):
    if not _lock.acquire(False):
        raise ValueError('已有备份或恢复正在运行')
    try:
        root = directory()
        source = root.parent
        name = datetime.now().strftime('yun-%Y%m%d-%H%M%S-') + uuid.uuid4().hex[:12]
        out = root / (name + ('.yun' if password else '.zip'))
        with tempfile.TemporaryDirectory(dir=root) as work:
            work = Path(work)
            snapshot = work / 'yunerp.db'
            with closing(db.get_connection()) as live, closing(sqlite3.connect(snapshot)) as copy:
                live.backup(copy, pages=256)
            counts = _counts(snapshot)
            key = source / '.secret_key'
            external = bool(os.getenv('SECRET_KEY'))
            if not external and (key.is_symlink() or not key.is_file() or key.read_text().strip() != Config.SECRET_KEY):
                raise ValueError('本地密钥缺失或不匹配，已停止备份')
            archive = work / 'data.zip'
            with ZipFile(archive, 'w', ZIP_DEFLATED) as z:
                z.write(snapshot, 'yunerp.db')
                if not external:
                    z.write(key, '.secret_key')
                for folder in ('uploads', 'gallery'):
                    base = source / folder
                    if base.is_symlink() or base.resolve() != base.absolute():
                        raise ValueError('图片目录包含链接，无法备份')
                    for file in base.rglob('*'):
                        if file.is_symlink() or file.resolve() != file.absolute():
                            raise ValueError('图片目录包含链接，无法备份')
                        if file.is_file():
                            z.write(file, file.relative_to(source).as_posix())
                z.writestr('manifest.json', json.dumps({'format': 1, 'externalKey': external, 'counts': counts,
                                                        'files': len(z.filelist)}))
            if password:
                _crypt(archive, work / 'data.yun', password, True)
                archive = work / 'data.yun'
            archive.rename(out)
        return dict(describe(out), summary='已备份 ' + out.name, externalKey=external)
    finally:
        _lock.release()


def _extract(archive, dest):
    with ZipFile(archive) as z:
        info = json.loads(z.read('manifest.json'))
        if (not isinstance(info, dict) or info.get('format') != 1 or type(info.get('files')) is not int
                or type(info.get('externalKey')) is not bool or len(z.filelist) != info['files'] + 1
                or len(set(z.namelist())) != len(z.filelist)):
            raise ValueError('备份版本或文件清单不完整')
        if sum(i.file_size for i in z.filelist) > shutil.disk_usage(dest).free:
            raise ValueError('磁盘空间不足')
        for item in z.filelist:
            name = item.filename
            if name == 'manifest.json':
                continue
            parts = name.split('/')
            if (not (name in ('.secret_key', 'yunerp.db') or parts[0] in ('uploads', 'gallery'))
                    or any(not p or p in ('.', '..') or p.endswith(('.', ' ')) or ':' in p or '\\' in p
                           or os.path.isabs(p) or getattr(os.path, 'isreserved', lambda _: False)(p) for p in parts)):
                raise ValueError('备份存在不允许的文件名')
            path = dest.joinpath(*parts)
            if not path.resolve().is_relative_to(dest.resolve()):
                raise ValueError('备份路径无效')
            path.parent.mkdir(parents=True, exist_ok=True)
            with z.open(item) as src, path.open('xb') as dst:
                shutil.copyfileobj(src, dst, _block)
        if not info['externalKey'] and not (dest / '.secret_key').read_bytes().strip():
            raise ValueError('缺少密钥')
        if _counts(dest / 'yunerp.db') != info['counts']:
            raise ValueError('数据库记录数与快照不符')
        return info


def inspect_backup(name, password='', restore=False):
    if not isinstance(name, str) or not _pattern.fullmatch(name):
        raise ValueError('备份名无效')
    root = directory()
    archive = root / name
    if not archive.is_file() or archive.is_symlink():
        raise ValueError('备份不存在')
    if not _lock.acquire(False):
        raise ValueError('已有备份或恢复正在运行')
    try:
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            dest = Path(tmp) / 'data'
            dest.mkdir()
            if archive.suffix == '.yun':
                clear = Path(tmp) / 'data.zip'
                _crypt(archive, clear, password, False)
                archive = clear
            info = _extract(archive, dest)
            if restore:
                restored = root / ('restored-' + uuid.uuid4().hex)
                dest.rename(restored)
                info['path'] = str(restored)
            return info
    except (BadZipFile, InvalidTag, KeyError, OSError, sqlite3.Error, RuntimeError):
        raise ValueError('密码错误、文件缺失或备份损坏，未改动正式数据') from None
    finally:
        _lock.release()
