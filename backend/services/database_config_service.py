"""Database connection preparation; active business storage remains SQLite."""
import importlib.util
import json
import socket
import ssl
from pathlib import Path

import db
from utils.security import encrypt_secret, decrypt_secret

DEFAULTS = {'targetType': 'sqlite', 'host': '127.0.0.1', 'port': 3306,
            'database': '', 'username': '', 'password': '', 'tls': False}


def load_config():
    row = db.query("SELECT data FROM app_settings WHERE key = 'database_connection'", one=True)
    return {**DEFAULTS, **(json.loads(row['data']) if row else {})}


def merge_config(data, current=None):
    if not isinstance(data, dict):
        raise ValueError('请求体必须是配置对象')
    config = dict(current if current is not None else load_config())
    if 'targetType' in data:
        if data['targetType'] not in ('sqlite', 'mysql'):
            raise ValueError('数据库类型只能是 SQLite 或 MySQL')
        config['targetType'] = data['targetType']
    for key, label, limit in (('host', '主机地址', 253), ('database', '数据库名', 64),
                              ('username', '账号', 128)):
        if key in data:
            if not isinstance(data[key], str) or len(data[key]) > limit or any(ord(c) < 32 for c in data[key]):
                raise ValueError(f'{label}格式无效')
            config[key] = data[key].strip()
    if any(c in config['host'] for c in ('/', '@', '?', '#', ' ')):
        raise ValueError('主机地址只填写域名或 IP，不包含协议、端口或路径')
    if 'port' in data:
        value = data['port']
        if isinstance(value, bool) or not str(value).isdigit() or not 1 <= int(value) <= 65535:
            raise ValueError('端口必须是 1 至 65535 的整数')
        config['port'] = int(value)
    for key in ('tls', 'clearPassword'):
        if key in data and not isinstance(data[key], bool):
            raise ValueError(f'{key} 必须是布尔值')
    if 'tls' in data:
        config['tls'] = data['tls']
    if 'password' in data:
        if not isinstance(data['password'], str) or len(data['password']) > 4096:
            raise ValueError('密码格式无效')
        # Empty input preserves an existing secret; never accept client ciphertext.
        if data['password']:
            if data['password'].startswith('enc$v1$'):
                raise ValueError('请填写原始密码')
            config['password'] = encrypt_secret(data['password'])
    if data.get('clearPassword'):
        config['password'] = ''
    if config['targetType'] == 'mysql' and not all(config[key] for key in ('host', 'database', 'username')):
        raise ValueError('请填写 MySQL 主机地址、数据库名和账号')
    return config


def public_config(config=None):
    config = config if config is not None else load_config()
    result = {key: value for key, value in config.items() if key != 'password'}
    result.update(hasPassword=bool(config['password']), activeType='sqlite', canSwitch=False,
                  mysqlDriverInstalled=importlib.util.find_spec('pymysql') is not None)
    return result


def save_config(data):
    config = merge_config(data)
    db.execute("INSERT INTO app_settings (key, data) VALUES ('database_connection', ?) "
               "ON CONFLICT(key) DO UPDATE SET data=excluded.data, updated_at=datetime('now')",
               (json.dumps(config, ensure_ascii=False),))
    return public_config(config)


def status():
    counts = {table: db.query(f'SELECT COUNT(*) AS total FROM {table}', one=True)['total']
              for table in ('products', 'notices', 'publish_tasks', 'publish_records', 'users')}
    path = Path(db.DB_PATH)
    size = sum(item.stat().st_size for item in (path, Path(str(path) + '-wal')) if item.exists())
    return {'activeType': 'sqlite', 'fileName': path.name, 'sizeBytes': size, 'counts': counts,
            'migrations': db.query('SELECT source, record_count AS recordCount, migrated_at AS migratedAt '
                                   'FROM json_data_migrations ORDER BY source')}


def test_connection(data):
    config = merge_config(data)
    if config['targetType'] == 'sqlite':
        db.query('SELECT 1', one=True)
        return {'ok': True, 'message': 'SQLite 连接正常，当前业务数据正在使用此数据库。'}
    try:
        import pymysql
    except ImportError:
        return {'ok': False, 'message': '后端尚未安装 MySQL 驱动，请安装 backend/requirements.txt 中的依赖后重试。'}
    connection = None
    try:
        connection = pymysql.connect(
            host=config['host'], port=config['port'], user=config['username'],
            password=decrypt_secret(config['password']), database=config['database'],
            charset='utf8mb4', connect_timeout=5, read_timeout=5, write_timeout=5,
            autocommit=False, local_infile=False,
            ssl=ssl.create_default_context() if config['tls'] else None,
        )
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
            if cursor.fetchone()[0] != 1:
                return {'ok': False, 'message': '连接已建立，但查询验证未通过。'}
        return {'ok': True, 'message': 'MySQL 连接和查询验证通过。当前业务数据仍使用 SQLite。'}
    except Exception as error:
        # Driver messages may contain credentials or DSNs: never echo them.
        code = error.args[0] if error.args else None
        if code in (1044, 1045, 1698):
            message = '账号、密码或数据库访问权限不正确，请检查后重试。'
        elif code == 1049:
            message = '数据库不存在，请先在 MySQL 中创建所填写的数据库。'
        elif isinstance(error, (ssl.SSLError, ssl.CertificateError)) or code == 2026:
            message = 'TLS 证书验证失败，请检查服务器证书和主机地址。'
        elif isinstance(error, (socket.timeout, OSError)) or code in (2002, 2003, 2006, 2013):
            message = '无法连接 MySQL，请检查地址、端口、网络和数据库服务状态。'
        else:
            message = 'MySQL 查询验证失败，请检查连接配置和数据库访问权限。'
        return {'ok': False, 'message': message}
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass
