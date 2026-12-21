"""SQLite persistence for the former JSON business models.

Indexed columns support relational queries; data preserves all nested and
extension fields without changing the API representation.
"""
import json


TABLE_FIELDS = {
    'products': {
        'status': ('status', 'unpublished'), 'title': ('title', ''),
        'grp': ('group', '未分组'), 'store': ('store', ''),
        'store_id': ('storeId', None), 'assignee': ('assignee', ''),
        'source_id': ('sourceId', ''), 'source_name': ('sourceName', ''),
        'source_link': ('sourceLink', ''), 'original_url': ('originalUrl', ''),
        'sku': ('sku', ''), 'product_id': ('productId', ''),
    },
    'notices': {},
    'publish_tasks': {'product_id': ('productId', ''), 'status': ('status', 'pending')},
    'publish_records': {
        'product_id': ('productId', ''), 'status': ('status', 'pending'),
        'store_name': ('storeName', ''), 'ozon_product_id': ('ozonProductId', None),
    },
    'users': {'username': ('username', '')},
}


def write_record(conn, table, data, *, insert=False):
    """Write full data and its index columns together, inside caller's transaction."""
    fields = TABLE_FIELDS[table]  # whitelist table names
    values = {column: data.get(key) if data.get(key) is not None else default
              for column, (key, default) in fields.items()}
    if table == 'products':
        url = data.get('originalUrl') or data.get('url') or ''
        values['original_url_base'] = url.split('?')[0].split('#')[0].rstrip('/')
    values['data'] = json.dumps(data, ensure_ascii=False, allow_nan=False)
    for column, key in (('created_at', 'createdAt'), ('updated_at', 'updatedAt')):
        if data.get(key):
            values[column] = data[key]
    columns = list(values)
    if insert:
        conn.execute(
            f"INSERT INTO {table} (id, {', '.join(columns)}) "
            f"VALUES ({', '.join('?' for _ in range(len(columns) + 1))})",
            [data['id'], *values.values()],
        )
    else:
        conn.execute(
            f"UPDATE {table} SET {', '.join(column + ' = ?' for column in columns)} WHERE id = ?",
            [*values.values(), data['id']],
        )
