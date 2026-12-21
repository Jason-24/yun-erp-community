"""One-time, transactional import. Original files remain untouched as backups."""
import json
from pathlib import Path

from models.business_store import TABLE_FIELDS, write_record


def migrate_json_business_data(conn, data_dir):
    """Fail closed on malformed/conflicting input; never mark a partial import done."""
    conn.execute('BEGIN IMMEDIATE')
    try:
        for table in TABLE_FIELDS:
            source = table + '.json'
            if conn.execute('SELECT 1 FROM json_data_migrations WHERE source = ?', (source,)).fetchone():
                continue
            path = Path(data_dir) / source
            records = []
            if path.exists():
                with path.open(encoding='utf-8-sig') as file:
                    records = json.load(file)
                if not isinstance(records, list):
                    raise ValueError(f'{source}: 需要记录数组，迁移已取消，原文件未修改')
            seen = set()
            for index, record in enumerate(records):
                if (not isinstance(record, dict) or not isinstance(record.get('id'), str)
                        or not record['id'] or record['id'] in seen):
                    raise ValueError(f'{source}: 第 {index + 1} 条记录 ID 缺失或重复，迁移已取消')
                seen.add(record['id'])
                existing = conn.execute(f'SELECT data FROM {table} WHERE id = ?', (record['id'],)).fetchone()
                if existing:
                    if json.loads(existing['data']) != record:
                        raise ValueError(f'{source}: 第 {index + 1} 条记录与 SQLite 冲突，迁移已取消')
                else:
                    write_record(conn, table, record, insert=True)
                saved = conn.execute(f'SELECT data FROM {table} WHERE id = ?', (record['id'],)).fetchone()
                if json.loads(saved['data']) != record:
                    raise ValueError(f'{source}: 数据校验失败，迁移已取消')
            conn.execute('INSERT INTO json_data_migrations (source, record_count) VALUES (?, ?)',
                         (source, len(records)))

        source = 'ai_models.json'
        if not conn.execute('SELECT 1 FROM json_data_migrations WHERE source = ?', (source,)).fetchone():
            path = Path(data_dir) / source
            count = 0
            if path.exists():
                with path.open(encoding='utf-8-sig') as file:
                    config = json.load(file)
                if not isinstance(config, dict) or not isinstance(config.get('providers', {}), dict):
                    raise ValueError('ai_models.json: 配置格式错误，迁移已取消')
                # Preserve encrypted secrets; encrypt any historical plaintext keys.
                from utils.security import encrypt_secret
                for provider in config.get('providers', {}).values():
                    if not isinstance(provider, dict):
                        raise ValueError('ai_models.json: 模型格式错误，迁移已取消')
                    if provider.get('api_key'):
                        provider['api_key'] = encrypt_secret(provider['api_key'])
                payload = json.dumps(config, ensure_ascii=False, allow_nan=False)
                existing = conn.execute("SELECT data FROM app_settings WHERE key = 'ai_models'").fetchone()
                if existing and json.loads(existing['data']) != config:
                    raise ValueError('ai_models.json: 与 SQLite 配置冲突，迁移已取消')
                if not existing:
                    conn.execute("INSERT INTO app_settings (key, data) VALUES ('ai_models', ?)", (payload,))
                count = 1
            conn.execute('INSERT INTO json_data_migrations (source, record_count) VALUES (?, ?)',
                         (source, count))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
