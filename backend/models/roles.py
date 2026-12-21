"""Local custom roles. Built-in administrators and their privileges are never assignable as flags."""
import json

from db import execute, query
from routes.access_policy import CATALOG, LABELS, REQUIRES, ROLES


def role_key(account):
    role_id = account.get('custom_role_id')
    return f'custom:{role_id}' if role_id is not None else account['role']


def describe_role(account):
    key = role_key(account)
    if key in ROLES:
        return LABELS[key], None
    row = query('SELECT name, permissions FROM custom_roles WHERE id=?', (account['custom_role_id'],), one=True)
    if not row:
        raise ValueError('角色不存在')
    return row['name'], json.loads(row['permissions'])


def access_fields(role, store_ids):
    custom_id = None
    if role not in ROLES:
        if not isinstance(role, str) or not role.startswith('custom:'):
            raise ValueError('请选择有效角色')
        row = query("SELECT id FROM custom_roles WHERE 'custom:' || id = ?", (role,), one=True)
        if not row:
            raise ValueError('角色不存在')
        # Older binaries can only see the least privileged built-in role.
        custom_id, role = row['id'], 'viewer'
    if role == 'admin' and store_ids is not None:
        raise ValueError('管理员必须拥有全部店铺权限')
    if store_ids is not None:
        if not isinstance(store_ids, list) or any(type(pk) is not int or pk < 1 for pk in store_ids):
            raise ValueError('店铺范围必须是有效的本地店铺编号列表')
        valid = {r['id'] for r in query('SELECT id FROM stores')}
        if not set(store_ids).issubset(valid):
            raise ValueError('店铺不存在，请刷新后重新选择')
        store_ids = json.dumps(sorted(set(store_ids)))
    return {'role': role, 'custom_role_id': custom_id, 'store_ids': store_ids}


def list_roles():
    rows = query("""SELECT r.*, COUNT(a.id) AS members FROM custom_roles r
                    LEFT JOIN accounts a ON a.custom_role_id=r.id GROUP BY r.id ORDER BY r.id""")
    return [{**row, 'permissions': json.loads(row['permissions']), 'key': f"custom:{row['id']}"} for row in rows]


def save_role(data, role_id=None):
    if not isinstance(data, dict) or set(data) != {'name', 'permissions'}:
        raise ValueError('请填写角色名称并选择权限')
    name = data['name'].strip() if isinstance(data['name'], str) else ''
    if not 1 <= len(name) <= 32 or name in LABELS.values() or name.lower() in ROLES:
        raise ValueError('角色名称须为 1 至 32 个字符，不能使用内置角色名称')
    keys = data['permissions']
    if not isinstance(keys, list) or not keys or any(not isinstance(k, str) or k not in CATALOG for k in keys):
        raise ValueError('请选择有效的业务权限')
    grants = set(keys)
    for key in keys:
        grants.update(REQUIRES.get(key, ()))
    values = name, json.dumps(sorted(grants))
    if role_id is None:
        role_id = execute('INSERT INTO custom_roles(name, permissions) VALUES (?, ?)', values)
    else:
        execute('UPDATE custom_roles SET name=?, permissions=? WHERE id=?', (*values, role_id))
    return next(row for row in list_roles() if row['id'] == role_id)
