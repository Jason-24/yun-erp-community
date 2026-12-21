"""Durable editor data; never merge unconfirmed edits into the platform list."""
import json
from datetime import datetime, timezone
from db import query, execute


def now():
    return datetime.now(timezone.utc).isoformat()


def read(product_id):
    row = query('SELECT * FROM online_product_editor WHERE product_id = ?', (product_id,), one=True)
    if not row:
        return None
    data = dict(row)
    data['snapshot'] = json.loads(data.pop('snapshot_json'))
    data['draft'] = json.loads(data.pop('draft_json') or 'null')
    return data


def save_snapshot(product_id, product):
    execute('''INSERT INTO online_product_editor(product_id, snapshot_json, fetched_at)
               VALUES (?, ?, ?) ON CONFLICT(product_id) DO UPDATE SET
               snapshot_json=excluded.snapshot_json, fetched_at=excluded.fetched_at''',
            (product_id, json.dumps(product, ensure_ascii=False), now()))


def save_draft(product_id, product, task_id=None):
    timestamp = now()
    execute('''INSERT INTO online_product_editor
               (product_id, draft_json, draft_saved_at, submitted_at, task_id) VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(product_id) DO UPDATE SET draft_json=excluded.draft_json,
               draft_saved_at=excluded.draft_saved_at, submitted_at=excluded.submitted_at,
               task_id=excluded.task_id''',
            (product_id, json.dumps(product, ensure_ascii=False), timestamp,
             timestamp if task_id is not None else None, str(task_id) if task_id is not None else None))


def discard_draft(product_id):
    execute('''UPDATE online_product_editor SET draft_json=NULL, draft_saved_at=NULL,
               submitted_at=NULL, task_id=NULL WHERE product_id=?''', (product_id,))


def save_stock_result(product_id, result, draft=None):
    """Keep warehouse feedback without changing the content task or other draft edits."""
    from db import get_connection
    conn = get_connection()
    try:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT draft_json, snapshot_json FROM online_product_editor WHERE product_id=?', (product_id,)).fetchone()
        if row:
            product = dict(draft) if isinstance(draft, dict) else json.loads(row['draft_json'] or row['snapshot_json'] or '{}')
            product.pop('_editorCache', None)
            product['stockUpdateResult'] = result
            product['warehouseStocks'] = [{'warehouseId': row['warehouseId'], 'stock': row['requested']}
                                          for row in result.get('rows', [result])]
            if result.get('warehouseId'):
                product['stockWarehouseId'] = result['warehouseId']
            product['stockUpdateRequested'] = result['status'] != 'verified'
            conn.execute('UPDATE online_product_editor SET draft_json=?, draft_saved_at=? WHERE product_id=?',
                         (json.dumps(product, ensure_ascii=False), now(), product_id))
        conn.commit()
    finally:
        conn.close()
