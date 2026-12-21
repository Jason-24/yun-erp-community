"""Last successful warehouse snapshots, scoped to a local store ID."""
import json
from datetime import datetime, timezone
from db import execute, query
from utils.store_scope import local_filter


def save(store_id, warehouses):
    timestamp = datetime.now(timezone.utc).isoformat()
    execute('''INSERT INTO store_warehouses(store_id, warehouses_json, synced_at) VALUES (?, ?, ?)
               ON CONFLICT(store_id) DO UPDATE SET warehouses_json=excluded.warehouses_json,
               synced_at=excluded.synced_at''', (store_id, json.dumps(warehouses, ensure_ascii=False), timestamp))
    return timestamp


def read(store_id=None):
    scope, args = local_filter('w.store_id')
    if store_id is not None:
        scope, args = 'w.store_id=?' + (' AND ' + scope if scope else ''), [store_id, *args]
    rows = query('''SELECT w.*, s.alias, s.store_id AS remote_id FROM store_warehouses w
                    JOIN stores s ON s.id=w.store_id''' + (' WHERE ' + scope if scope else ''), args)
    return [{**warehouse, 'storeId': str(row['store_id']), 'storeName': row['alias'] or row['remote_id'],
             'syncedAt': row['synced_at']} for row in rows for warehouse in json.loads(row['warehouses_json'])]
