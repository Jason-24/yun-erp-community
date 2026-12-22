"""
数据模型定义模块
定义商品、公告、发布任务、用户等核心数据结构
通过 SQLite 持久化业务数据，保持原有模型接口
"""
import json
import uuid
from contextlib import closing
from datetime import datetime, timezone
from db import get_connection, query
from models.business_store import write_record
from utils.store_scope import business_filter, product_filter


class BaseModel:
    """Business records persisted in SQLite; each write is a database transaction."""

    TABLE = ''

    @classmethod
    def generate_id(cls, prefix="id"):
        return f"{prefix}_{uuid.uuid4().hex[:10]}"

    @classmethod
    def now_iso(cls):
        return datetime.now(timezone.utc).isoformat()

    @classmethod
    def find_all(cls, filters=None):
        # Preserve legacy insertion order and exact Python filter semantics.
        scope, args = business_filter(cls.TABLE)
        where = ' WHERE ' + scope if scope else ''
        items = [json.loads(row['data']) for row in query(
            f'SELECT data FROM {cls.TABLE}{where} ORDER BY rowid', args)]
        if filters:
            for key, value in filters.items():
                if value is not None and value != '':
                    items = [item for item in items if item.get(key) == value]
        return items

    @classmethod
    def find_by_id(cls, item_id):
        scope, args = business_filter(cls.TABLE)
        row = query(f'SELECT data FROM {cls.TABLE} WHERE id = ?' + (' AND ' + scope if scope else ''),
                    [item_id, *args], one=True)
        return json.loads(row['data']) if row else None

    @classmethod
    def create(cls, data, *, draft=None):
        data = {**data, 'id': cls.generate_id(),
                'createdAt': cls.now_iso(), 'updatedAt': cls.now_iso()}
        conn = get_connection()
        try:
            with conn:
                if draft:
                    conn.execute('BEGIN IMMEDIATE')
                    prior = conn.execute('SELECT * FROM draft_requests WHERE owner=? AND token=?', draft[:2]).fetchone()
                    if prior:
                        prior_product = cls.find_by_id(prior['product'])
                        if not prior_product or prior['digest'] != draft[2] or prior_product.get('storeId') != data.get('storeId'):
                            raise ValueError('该草稿已保存，请回采集箱核对后继续编辑')
                        return prior_product
                write_record(conn, cls.TABLE, data, insert=True)
                if draft:
                    conn.execute('INSERT INTO draft_requests VALUES(?,?,?,?)', (*draft, data['id']))
        finally:
            conn.close()
        return data

    @classmethod
    def update(cls, item_id, update_data):
        conn = get_connection()
        try:
            # Lock before reading so parallel updates cannot overwrite each other's fields.
            conn.execute('BEGIN IMMEDIATE')
            scope, args = business_filter(cls.TABLE)
            row = conn.execute(f'SELECT data FROM {cls.TABLE} WHERE id = ?' + (' AND ' + scope if scope else ''),
                               [item_id, *args]).fetchone()
            if not row:
                conn.rollback()
                return None
            data = {**json.loads(row['data']), **update_data,
                    'id': item_id, 'updatedAt': cls.now_iso()}
            write_record(conn, cls.TABLE, data)
            conn.commit()
            return data
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @classmethod
    def delete(cls, item_id):
        conn = get_connection()
        try:
            with conn:
                scope, args = business_filter(cls.TABLE)
                return conn.execute(f'DELETE FROM {cls.TABLE} WHERE id = ?' + (' AND ' + scope if scope else ''),
                                    [item_id, *args]).rowcount > 0
        finally:
            conn.close()

    @classmethod
    def count(cls, filters=None):
        if filters:
            return len(cls.find_all(filters))
        return query(f'SELECT COUNT(*) AS total FROM {cls.TABLE}', one=True)['total']


class Product(BaseModel):
    """商品模型"""
    TABLE = 'products'

    @classmethod
    def find_page(cls, page, size, *, status='', group='', keyword='', view='', created_date='', store_id=''):
        """Filter and page before decoding the nested SKU and image data."""
        from utils import workbench_filters

        scope, args = product_filter(store_id)
        where = [scope] if scope else []
        if status:
            where.append("status = ? AND json_extract(data, '$.status') = ?")
            args.extend([status, status])
        if group:
            where.append("grp = ? AND json_extract(data, '$.group') = ?")
            args.extend([group, group])
        if view == 'pending':
            where.append("""status = 'unpublished' AND json_type(data, '$.status') IS NOT 'null'
                         AND COALESCE(json_extract(data, '$.publishStatus'), '') NOT IN
                         ('processing', 'published', 'published_with_errors', 'failed')""")
        if created_date:
            where.append("workbench_day(json_extract(data, '$.createdAt')) = ?")
            args.append(workbench_filters.workbench_date() if created_date == 'today' else created_date)
        if keyword:
            # SQLite lower() is ASCII-only. Keep Cyrillic matching and literal %/_ searches.
            fields = ['title', 'source_id', 'source_name', 'assignee',
                      "json_extract(data, '$.category')", "json_extract(data, '$.note')", 'sku']
            where.append('(' + ' OR '.join(f'instr(unicode_lower({field}), ?)' for field in fields) + ')')
            args.extend([keyword.lower()] * len(fields))
        clause = ' WHERE ' + ' AND '.join(where) if where else ''
        with closing(get_connection()) as conn:
            if keyword:
                conn.create_function('unicode_lower', 1, lambda v: str(v or '').lower())
            if created_date:
                conn.create_function('workbench_day', 1, lambda t: workbench_filters.workbench_date(t) if t else '')
            # Keep count and page in one read snapshot while background jobs are updating products.
            conn.execute('BEGIN')
            total = conn.execute('SELECT COUNT(*) FROM products' + clause, args).fetchone()[0]
            offset = (page - 1) * size
            if offset >= total:
                return [], total
            # Match idx_products_list. rowid breaks ties in the original insertion order.
            rows = conn.execute('SELECT data FROM products' + clause + """
                                ORDER BY CASE WHEN json_valid(data) THEN COALESCE(json_extract(data, '$.createdAt'), '') ELSE '' END DESC,
                                         rowid ASC LIMIT ? OFFSET ?""",
                                [*args, size, offset]).fetchall()
        return [json.loads(row['data']) for row in rows], total

    @classmethod
    def create(cls, data, *, draft=None):
        """创建商品，设置默认字段"""
        defaults = {
            "status": "unpublished",       # unpublished/scheduled/published
            "publishStatus": None,
            "publishTaskId": None,
            "ozonProductId": None,
            "aiDescription": None,
            # 基础信息
            "title": "",
            "price": 0,
            "priceRange": "",
            "originalUrl": "",
            "platform": "ozon",
            "productId": "",
            "description": "",
            "category": "",
            "categoryId": "",
            "brand": "",
            # 图片资源
            "images": [],                  # 主图列表
            "detailImages": [],            # 详情页图片列表
            # SKU / 规格
            "skuList": [],                 # SKU 列表 [{name, skuId, price, stock, sales}]
            "variants": [],                # 规格选项 [{name, options}]
            "skus": [],                    # 编辑后的 SKU 行 [{combo, price, oldPrice, sourcePrice, stock, ...}]
            "attributes": [],               # 产品属性 [{id|name, value, dictionary_value_id?}]
            # 卖家信息
            "seller": None,                # {name, shopId}
            "weight": "",
            # 采集页所需字段
            "group": "未分组",
            "store": "",
            "storeId": None,
            "assignee": "",
            "sourcePrice": None,
            "sourceId": "",
            "sourceLink": "",
            "sourceName": "",
            "note": "",
            "claimedAt": None,
            # 编辑弹窗所需字段
            "skuAttrs": [],
            "descriptionCategoryId": None,
            "typeId": None,
            "categoryMatch": None,          # 类目自动匹配结果 {matched, confidence, label, sourceCategory, candidates}
            "weightValue": None,
            "weightUnit": "g",
            "dimensions": {},
            "vat": "",
            "offerId": "",
            "barcodes": [],
        }
        defaults.update(data)
        return super().create(defaults, draft=draft)

    @classmethod
    def get_status_stats(cls, store_id=''):
        """Aggregate in SQLite without decoding every product's images/SKUs in Python."""
        stats = {
            "unpublished": 0,
            "scheduled": 0,
            "published": 0,
        }
        # Missing status defaults to unpublished; explicit JSON null remains
        # uncounted, matching the original Python predicate and legacy records.
        # Damaged/non-object legacy rows must not prevent index creation/writes.
        scope, args = product_filter(store_id)
        rows = query("""SELECT CASE WHEN json_valid(data) THEN
                                   CASE WHEN json_type(data) != 'object' THEN NULL
                                        WHEN json_type(data, '$.status') IS NULL
                                        THEN 'unpublished' ELSE json_extract(data, '$.status') END
                              END AS status,
                               COUNT(*) AS total
                        FROM products """ + ('WHERE ' + scope if scope else '') + " GROUP BY 1", args)
        for row in rows:
            if row['status'] in stats:
                stats[row['status']] = row['total']
        return stats

    @classmethod
    def find_by_original_url(cls, url, store_id=None):
        """通过源 URL 查找商品（用于已发布回查）

        匹配规则：
        1. originalUrl 完全匹配
        2. url 字段匹配（兼容旧数据）
        3. 去除 query 参数后匹配
        """
        if not url:
            return None
        url_base = url.split('?')[0].split('#')[0].rstrip('/')
        for item in cls.find_all():
            if store_id and str(item.get('storeId') or '') != str(store_id):
                continue
            item_url = item.get('originalUrl', '') or item.get('url', '')
            if item_url and (item_url == url or
                    item_url.split('?')[0].split('#')[0].rstrip('/') == url_base):
                return item
        return None

    @classmethod
    def find_by_sku(cls, sku, store_id=None):
        """通过源 SKU 查找商品（用于已发布回查）"""
        if not sku:
            return None
        for item in cls.find_all():
            if store_id and str(item.get('storeId') or '') != str(store_id):
                continue
            if item.get('sku') == sku or item.get('productId') == sku:
                return item
            for entry in item.get('skuList') or []:
                if isinstance(entry, dict) and (entry.get('sku') == sku or entry.get('skuId') == sku):
                    return item
        return None


class Notice(BaseModel):
    """公告模型"""
    TABLE = 'notices'


class PublishTask(BaseModel):
    """发布任务模型"""
    TABLE = 'publish_tasks'

    @classmethod
    def find_recent_published(cls, cutoff):
        """Filter indexed statuses and UTC dates before loading task JSON."""
        return [json.loads(row['data']) for row in query(
            "SELECT data FROM publish_tasks WHERE status IN ('published','published_with_errors') "
            'AND julianday(created_at) >= julianday(?) ORDER BY rowid', (cutoff,))]

    @classmethod
    def create(cls, data):
        """创建发布任务，设置默认状态"""
        defaults = {
            "status": "pending",
            "error": None,
            "ozonProductId": None,
            "ozonTaskId": None,
        }
        defaults.update(data)
        return super().create(defaults)


class PublishRecord(BaseModel):
    """上架记录模型"""
    TABLE = 'publish_records'

    @classmethod
    def create(cls, data):
        """创建上架记录，设置默认字段"""
        defaults = {
            "productId": None,
            "title": "",
            "price": 0,
            "images": [],
            "status": "pending",       # pending/processing/published/failed/cancelled/published_with_errors
            "platform": "ozon",
            "storeId": None,
            "storeName": "",
            "sourceUrl": "",
            "sourceName": "",
            "sourceId": "",
            "publisher": "",
            "ozonProductId": None,
            "ozonTaskId": None,
            "error": None,
            "errors": [],
            "note": "",
        }
        defaults.update(data)
        return super().create(defaults)

    @classmethod
    def get_stats(cls):
        """获取各状态统计"""
        items = cls.find_all()
        stats = {
            "pending": 0,
            "processing": 0,
            "published": 0,
            "failed": 0,
            "cancelled": 0,
            "published_with_errors": 0,
        }
        for item in items:
            s = item.get("status", "pending")
            if s in stats:
                stats[s] += 1
        return stats


class User(BaseModel):
    """用户模型"""
    TABLE = 'users'
