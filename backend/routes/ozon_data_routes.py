"""
Ozon SKU 数据缓存 API 路由
前端通过 seller-bridge 借权从 seller.ozon.ru 获取 sales/variant 数据聚合后缓存到本地
供 popup / ERP 管理面板 / 数据卡片复用，避免重复请求 seller.ozon.ru

接口:
- POST   /api/ozon/sku_data              提交（upsert）单个 SKU 聚合数据
- POST   /api/ozon/sku_data/batch        批量提交
- GET    /api/ozon/sku_data               列表查询（分页 + 关键词）
- GET    /api/ozon/sku_data/<sku>         查询单个 SKU 缓存
- DELETE /api/ozon/sku_data/<sku>         删除单个缓存
- POST   /api/ozon/sku_data/batch_get     批量查询（按 sku 数组）

类目数据浏览（「店铺管理 → 类目数据」页）:
- GET    /api/ozon-data/categories        分页浏览类目映射库
- GET    /api/ozon-data/attributes        分页浏览类目属性库
- GET    /api/ozon-data/attribute-values  浏览某个字典的可选值
- GET    /api/ozon-data/type-ids          已同步属性的 L3 类目列表
"""
import json
from flask import Blueprint, request
from db import get_connection
from utils.response import success_response, error_response, paginate_response, handle_errors
from utils.validators import extract_pagination

ozon_data_bp = Blueprint('ozon_data', __name__)


@ozon_data_bp.route('/ozon/sku_data', methods=['POST'])
@handle_errors
def upsert_sku_data():
    """提交（upsert）单个 SKU 聚合数据

    请求体:
    {
        "sku": "xxx",            // 必填
        "title": "商品标题",      // 可空
        "data": {...},           // 必填，聚合后的字段对象
        "source": "seller_bridge" // 可空，数据来源
    }
    """
    data = request.get_json()
    if not data:
        return error_response("请求体不能为空")

    sku = str(data.get('sku') or '').strip()
    if not sku:
        return error_response("sku 不能为空")

    payload = data.get('data')
    if payload is None:
        return error_response("data 不能为空")

    title = str(data.get('title') or '').strip()
    source = str(data.get('source') or 'seller_bridge').strip()
    data_str = json.dumps(payload, ensure_ascii=False)

    conn = get_connection()
    try:
        conn.execute(
            """INSERT INTO ozon_sku_data (sku, title, data, source, created_at, updated_at)
               VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))
               ON CONFLICT(sku) DO UPDATE SET
                   title = excluded.title,
                   data = excluded.data,
                   source = excluded.source,
                   updated_at = datetime('now')""",
            (sku, title, data_str, source),
        )
        conn.commit()
    finally:
        conn.close()

    return success_response(data={'sku': sku, 'cached': True}, msg="SKU 数据已缓存")


@ozon_data_bp.route('/ozon/sku_data/batch', methods=['POST'])
@handle_errors
def batch_upsert_sku_data():
    """批量提交 SKU 聚合数据

    请求体:
    {
        "items": [
            {"sku": "xxx", "title": "...", "data": {...}, "source": "..."},
            ...
        ]
    }
    """
    data = request.get_json()
    if not data or not isinstance(data.get('items'), list):
        return error_response("items 必须是数组")

    items = data['items']
    if not items:
        return error_response("items 不能为空")

    conn = get_connection()
    success_count = 0
    try:
        for item in items:
            sku = str(item.get('sku') or '').strip()
            if not sku:
                continue
            payload = item.get('data')
            if payload is None:
                continue
            title = str(item.get('title') or '').strip()
            source = str(item.get('source') or 'seller_bridge').strip()
            data_str = json.dumps(payload, ensure_ascii=False)
            conn.execute(
                """INSERT INTO ozon_sku_data (sku, title, data, source, created_at, updated_at)
                   VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))
                   ON CONFLICT(sku) DO UPDATE SET
                       title = excluded.title,
                       data = excluded.data,
                       source = excluded.source,
                       updated_at = datetime('now')""",
                (sku, title, data_str, source),
            )
            success_count += 1
        conn.commit()
    finally:
        conn.close()

    return success_response(data={'success': success_count, 'total': len(items)},
                           msg=f"批量缓存完成（{success_count}/{len(items)}）")


@ozon_data_bp.route('/ozon/sku_data/batch_get', methods=['POST'])
@handle_errors
def batch_get_sku_data():
    """批量查询 SKU 缓存

    请求体:
    {
        "skus": ["sku1", "sku2", ...]
    }
    """
    data = request.get_json()
    if not data or not isinstance(data.get('skus'), list):
        return error_response("skus 必须是数组")

    skus = [str(s).strip() for s in data['skus'] if s]
    if not skus:
        return error_response("skus 不能为空")

    placeholders = ','.join('?' * len(skus))
    conn = get_connection()
    try:
        rows = conn.execute(
            f"SELECT sku, title, data, source, updated_at FROM ozon_sku_data WHERE sku IN ({placeholders})",
            skus,
        ).fetchall()
    finally:
        conn.close()

    result = {}
    for row in rows:
        try:
            result[row['sku']] = {
                'sku': row['sku'],
                'title': row['title'],
                'data': json.loads(row['data']),
                'source': row['source'],
                'updatedAt': row['updated_at'],
            }
        except (json.JSONDecodeError, KeyError):
            continue

    return success_response(data={'items': result, 'found': len(result), 'requested': len(skus)})


@ozon_data_bp.route('/ozon/sku_data/<sku>', methods=['GET'])
@handle_errors
def get_sku_data(sku):
    """查询单个 SKU 缓存"""
    sku = str(sku).strip()
    if not sku:
        return error_response("sku 不能为空")

    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT sku, title, data, source, created_at, updated_at FROM ozon_sku_data WHERE sku = ?",
            (sku,),
        ).fetchone()
    finally:
        conn.close()

    if not row:
        return error_response("未找到 SKU 缓存", 404)

    try:
        data_obj = json.loads(row['data'])
    except json.JSONDecodeError:
        data_obj = {}

    return success_response(data={
        'sku': row['sku'],
        'title': row['title'],
        'data': data_obj,
        'source': row['source'],
        'createdAt': row['created_at'],
        'updatedAt': row['updated_at'],
    })


@ozon_data_bp.route('/ozon/sku_data/<sku>', methods=['DELETE'])
@handle_errors
def delete_sku_data(sku):
    """删除单个 SKU 缓存"""
    sku = str(sku).strip()
    if not sku:
        return error_response("sku 不能为空")

    conn = get_connection()
    try:
        cur = conn.execute("DELETE FROM ozon_sku_data WHERE sku = ?", (sku,))
        conn.commit()
        deleted = cur.rowcount
    finally:
        conn.close()

    if deleted == 0:
        return error_response("未找到 SKU 缓存", 404)

    return success_response(msg=f"已删除 SKU {sku} 的缓存")


@ozon_data_bp.route('/ozon/sku_data', methods=['GET'])
@handle_errors
def list_sku_data():
    """SKU 缓存列表（分页 + 关键词搜索）

    查询参数:
    - keyword: 按 sku 或 title 模糊匹配
    - source: 按数据来源筛选
    """
    pagination = extract_pagination(request.args)
    keyword = request.args.get('keyword', '').strip()
    source = request.args.get('source', '').strip()

    conn = get_connection()
    try:
        sql = "SELECT sku, title, source, created_at, updated_at FROM ozon_sku_data WHERE 1=1"
        params = []
        if keyword:
            sql += " AND (sku LIKE ? OR title LIKE ?)"
            params.extend([f'%{keyword}%', f'%{keyword}%'])
        if source:
            sql += " AND source = ?"
            params.append(source)

        # 总数
        count_sql = sql.replace("SELECT sku, title, source, created_at, updated_at", "SELECT COUNT(*) AS cnt")
        total = conn.execute(count_sql, params).fetchone()['cnt']

        # 分页
        sql += " ORDER BY updated_at DESC LIMIT ? OFFSET ?"
        params.extend([pagination['pageSize'], (pagination['page'] - 1) * pagination['pageSize']])
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()

    items = [{
        'sku': row['sku'],
        'title': row['title'],
        'source': row['source'],
        'createdAt': row['created_at'],
        'updatedAt': row['updated_at'],
    } for row in rows]

    return paginate_response(items, total, **pagination)


# ============================================================
# 类目数据浏览（只读）
# 对应前端「店铺管理 → 类目数据」页，数据来自定时任务/手动同步写入的本地表
# ============================================================

# 每页最多返回多少行，防止前端传超大 pageSize 把内存打爆
_MAX_PAGE_SIZE = 500


def _safe_int(value, default=0):
    """把查询参数安全转成整数，失败或非法值回退到 default"""
    try:
        if value is None or str(value).strip() == '':
            return default
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _like(keyword):
    """构造 LIKE 参数并转义 SQL 通配符（用户输入的 % 和 _ 按字面匹配）"""
    escaped = keyword.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    return f'%{escaped}%'


def _page_args():
    """统一解析分页参数：page / pageSize（限幅）"""
    page = max(1, _safe_int(request.args.get('page'), 1))
    page_size = _safe_int(request.args.get('pageSize'), 50)
    if page_size < 1:
        page_size = 50
    page_size = min(page_size, _MAX_PAGE_SIZE)
    return page, page_size


def _flag(name):
    """解析布尔查询参数：1/true/yes/on 视为真"""
    return str(request.args.get(name, '')).strip().lower() in ('1', 'true', 'yes', 'on')


def _last_sync(sync_type):
    """取某类同步最后一次成功记录，返回 (时间, 条数, 耗时)"""
    conn = get_connection()
    try:
        row = conn.execute(
            """SELECT created_at, finished_at, total_count, duration_seconds
               FROM ozon_category_sync_log
               WHERE sync_type = ? AND status = 'success'
               ORDER BY id DESC LIMIT 1""",
            (sync_type,),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return None, None, None
    at = row['finished_at'] or row['created_at']
    duration = round(float(row['duration_seconds'] or 0), 2)
    return at, row['total_count'], duration


@ozon_data_bp.route('/ozon-data/categories', methods=['GET'])
@handle_errors
def browse_ozon_categories():
    """分页浏览类目映射库（ozon_categories）

    查询参数: page / pageSize / keyword / level(1|2|3)
    """
    page, page_size = _page_args()
    keyword = request.args.get('keyword', '').strip()
    level = _safe_int(request.args.get('level'), 0)

    where = ['1=1']
    params = []
    if level in (1, 2, 3):
        where.append('level = ?')
        params.append(level)
    if keyword:
        like = _like(keyword)
        where.append(
            '(category_name LIKE ? ESCAPE \'\\\' OR category_name_zh LIKE ? ESCAPE \'\\\' '
            'OR category_name_ru LIKE ? ESCAPE \'\\\' '
            'OR CAST(description_category_id AS TEXT) = ? OR CAST(type_id AS TEXT) = ?)'
        )
        exact = keyword
        params.extend([like, like, like, exact, exact])
    where_sql = ' AND '.join(where)

    conn = get_connection()
    try:
        total = conn.execute(
            f'SELECT COUNT(*) AS cnt FROM ozon_categories WHERE {where_sql}', params
        ).fetchone()['cnt']
        rows = conn.execute(
            f"""SELECT level, description_category_id, type_id, parent_id,
                       category_name, category_name_zh, category_name_ru, disabled
                FROM ozon_categories
                WHERE {where_sql}
                ORDER BY level ASC, description_category_id ASC, id ASC
                LIMIT ? OFFSET ?""",
            params + [page_size, (page - 1) * page_size],
        ).fetchall()
        # 统计条始终基于全库，不受当前筛选影响
        level_rows = conn.execute(
            'SELECT level, COUNT(*) AS cnt FROM ozon_categories GROUP BY level'
        ).fetchall()
    finally:
        conn.close()

    by_level = {row['level']: row['cnt'] for row in level_rows}
    stats = {
        'total': sum(by_level.values()),
        'l1': by_level.get(1, 0),
        'l2': by_level.get(2, 0),
        'l3': by_level.get(3, 0),
    }
    items = [{
        'level': row['level'],
        'description_category_id': row['description_category_id'],
        'type_id': row['type_id'],
        'parent_id': row['parent_id'],
        'category_name': row['category_name'],
        'category_name_zh': row['category_name_zh'],
        'category_name_ru': row['category_name_ru'],
        'disabled': row['disabled'],
    } for row in rows]

    at, count, duration = _last_sync('category_tree')
    return paginate_response(
        items, total, page=page, page_size=page_size,
        stats=stats, lastSyncAt=at, lastSyncCount=count, lastSyncDuration=duration,
    )


@ozon_data_bp.route('/ozon-data/attributes', methods=['GET'])
@handle_errors
def browse_ozon_attributes():
    """分页浏览类目属性库（ozon_category_attributes）

    查询参数: page / pageSize / keyword / typeId / requiredOnly / dictionaryOnly
    """
    page, page_size = _page_args()
    keyword = request.args.get('keyword', '').strip()
    type_id = _safe_int(request.args.get('typeId'), 0)

    where = ['1=1']
    params = []
    if type_id:
        where.append('a.type_id = ?')
        params.append(type_id)
    if _flag('requiredOnly'):
        where.append('a.is_required = 1')
    if _flag('dictionaryOnly'):
        where.append('a.dictionary_id > 0')
    if keyword:
        like = _like(keyword)
        where.append(
            "(a.name LIKE ? ESCAPE '\\' OR a.name_zh LIKE ? ESCAPE '\\' "
            "OR a.name_ru LIKE ? ESCAPE '\\' OR a.group_name LIKE ? ESCAPE '\\' "
            'OR CAST(a.attribute_id AS TEXT) = ? OR CAST(a.dictionary_id AS TEXT) = ?)'
        )
        params.extend([like, like, like, like, keyword, keyword])
    where_sql = ' AND '.join(where)

    # 属性表只存 description_category_id + type_id，类目中文名需要回查 L3 节点
    from_clause = (
        'FROM ozon_category_attributes a '
        'LEFT JOIN ozon_categories c ON c.type_id = a.type_id AND c.level = 3 '
    )

    conn = get_connection()
    try:
        total = conn.execute(
            f'SELECT COUNT(*) AS cnt FROM ozon_category_attributes a WHERE {where_sql}', params
        ).fetchone()['cnt']
        rows = conn.execute(
            f"""SELECT a.type_id, a.description_category_id, a.attribute_id,
                       a.name, a.name_zh, a.name_ru, a.attr_type, a.is_required,
                       a.dictionary_id, a.group_name,
                       c.category_name, c.category_name_zh, c.category_name_ru
                {from_clause}
                WHERE {where_sql}
                ORDER BY a.type_id ASC, a.attribute_id ASC
                LIMIT ? OFFSET ?""",
            params + [page_size, (page - 1) * page_size],
        ).fetchall()
        # 统计条基于全库
        stats_row = conn.execute(
            """SELECT COUNT(*) AS total,
                      COUNT(DISTINCT type_id) AS synced_types,
                      SUM(CASE WHEN is_required = 1 THEN 1 ELSE 0 END) AS required_count,
                      SUM(CASE WHEN dictionary_id > 0 THEN 1 ELSE 0 END) AS dict_count
               FROM ozon_category_attributes"""
        ).fetchone()
    finally:
        conn.close()

    stats = {
        'total': stats_row['total'] or 0,
        'syncedTypes': stats_row['synced_types'] or 0,
        'requiredCount': stats_row['required_count'] or 0,
        'dictCount': stats_row['dict_count'] or 0,
    }
    items = [{
        'type_id': row['type_id'],
        'description_category_id': row['description_category_id'],
        'attribute_id': row['attribute_id'],
        'name': row['name'],
        'name_zh': row['name_zh'],
        'name_ru': row['name_ru'],
        'attr_type': row['attr_type'],
        'is_required': row['is_required'],
        'dictionary_id': row['dictionary_id'],
        'group_name': row['group_name'],
        'category_name': row['category_name'] or row['category_name_zh'] or '',
    } for row in rows]

    at, count, duration = _last_sync('attributes')
    return paginate_response(
        items, total, page=page, page_size=page_size,
        stats=stats, lastSyncAt=at, lastSyncCount=count, lastSyncDuration=duration,
    )


@ozon_data_bp.route('/ozon-data/attribute-values', methods=['GET'])
@handle_errors
def browse_ozon_attribute_values():
    """浏览某个字典的可选值（ozon_attribute_dictionary_values）

    查询参数: dictionaryId（必填）/ typeId / keyword / page / pageSize
    同一 dictionary_id 可能被多个类目共享，传 typeId 时只取该类型下的值。
    """
    dictionary_id = _safe_int(request.args.get('dictionaryId'), 0)
    if not dictionary_id:
        return error_response('缺少参数 dictionaryId', 400)

    page, page_size = _page_args()
    type_id = _safe_int(request.args.get('typeId'), 0)
    keyword = request.args.get('keyword', '').strip()

    where = ['dictionary_id = ?']
    params = [dictionary_id]
    if type_id:
        where.append('type_id = ?')
        params.append(type_id)
    if keyword:
        like = _like(keyword)
        where.append(
            "(value LIKE ? ESCAPE '\\' OR value_zh LIKE ? ESCAPE '\\' "
            "OR value_ru LIKE ? ESCAPE '\\')"
        )
        params.extend([like, like, like])
    where_sql = ' AND '.join(where)

    conn = get_connection()
    try:
        total = conn.execute(
            f'SELECT COUNT(*) AS cnt FROM ozon_attribute_dictionary_values WHERE {where_sql}',
            params,
        ).fetchone()['cnt']
        rows = conn.execute(
            f"""SELECT dictionary_id, attribute_id, type_id, value_id,
                       value, value_zh, value_ru, picture_url
                FROM ozon_attribute_dictionary_values
                WHERE {where_sql}
                ORDER BY value_id ASC, id ASC
                LIMIT ? OFFSET ?""",
            params + [page_size, (page - 1) * page_size],
        ).fetchall()
    finally:
        conn.close()

    items = [{
        'dictionary_id': row['dictionary_id'],
        'attribute_id': row['attribute_id'],
        'type_id': row['type_id'],
        'value_id': row['value_id'],
        'value': row['value'],
        'value_zh': row['value_zh'],
        'value_ru': row['value_ru'],
        'picture_url': row['picture_url'],
    } for row in rows]
    return paginate_response(items, total, page=page, page_size=page_size)


@ozon_data_bp.route('/ozon-data/type-ids', methods=['GET'])
@handle_errors
def list_ozon_data_type_ids():
    """已同步属性的 L3 类目列表（属性页筛选下拉用）"""
    conn = get_connection()
    try:
        rows = conn.execute(
            """SELECT a.type_id,
                      COUNT(*) AS attr_count,
                      MAX(c.category_name) AS category_name,
                      MAX(c.category_name_zh) AS category_name_zh
               FROM ozon_category_attributes a
               LEFT JOIN ozon_categories c ON c.type_id = a.type_id AND c.level = 3
               GROUP BY a.type_id
               ORDER BY attr_count DESC, a.type_id ASC"""
        ).fetchall()
    finally:
        conn.close()

    items = [{
        'type_id': row['type_id'],
        'attr_count': row['attr_count'],
        'category_name': row['category_name_zh'] or row['category_name'] or '',
    } for row in rows]
    return success_response(items)
