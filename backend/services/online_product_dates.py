"""Persist platform creation dates separately from local import/update times."""
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone

from db import get_connection, query

DISPLAY_TIMEZONE = timezone(timedelta(hours=8))


def platform_time(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except (ValueError, TypeError, OverflowError):
        return None


def sync_scope(mode='full', date_from=None, date_to=None):
    if mode not in ('full', 'created_range', 'dates_only'):
        raise ValueError('同步方式仅支持全部商品、商品创建日期范围或补齐上架时间')
    if mode in ('full', 'dates_only'):
        if date_from or date_to:
            raise ValueError('全部商品同步或补齐日期不应包含日期条件')
        return {'mode': mode}
    try:
        start, end = date.fromisoformat(date_from), date.fromisoformat(date_to)
    except (ValueError, TypeError):
        raise ValueError('请选择有效的商品创建日期范围')
    if start > end:
        raise ValueError('开始日期不能晚于结束日期')
    if end > datetime.now(DISPLAY_TIMEZONE).date():
        raise ValueError('商品创建日期不能晚于今天（北京时间）')
    return {'mode': mode, 'dateFrom': start.isoformat(), 'dateTo': end.isoformat(), 'dateTimezone': 'Asia/Shanghai'}


def in_scope(created_at, run):
    timestamp = platform_time(created_at)
    if not timestamp:
        return None
    start = datetime.combine(date.fromisoformat(run['dateFrom']), time.min, DISPLAY_TIMEZONE)
    end = datetime.combine(date.fromisoformat(run['dateTo']) + timedelta(days=1), time.min, DISPLAY_TIMEZONE)
    return start <= timestamp < end


def known_dates(store_id, product_ids=None):
    sql = 'SELECT ozon_product_id,platform_created_at FROM online_product_date_index WHERE store_id=?'
    params = [store_id]
    if product_ids is not None:
        if not product_ids:
            return {}
        sql += ' AND ozon_product_id IN (' + ','.join('?' for _ in product_ids) + ')'
        params.extend(product_ids)
    return {str(row['ozon_product_id']): row['platform_created_at'] for row in query(sql, params)}


def with_platform_dates(items):
    """Add platform dates to local API snapshots without any Ozon requests."""
    groups = {}
    for item in items:
        if item.get('storeId') and (item.get('ozonProductId') or item.get('productId')):
            groups.setdefault(str(item['storeId']), set()).add(str(item.get('ozonProductId') or item['productId']))
    dates = {store_id: known_dates(store_id, sorted(ids)) for store_id, ids in groups.items()}
    return [{**item, 'ozonCreatedAt': dates.get(str(item.get('storeId')), {}).get(
        str(item.get('ozonProductId') or item.get('productId')))} for item in items]


def save_dates(store_id, infos):
    values = []
    for info in infos:
        if not isinstance(info, dict) or not info.get('id'):
            continue
        created = platform_time(info.get('created_at'))
        if created:
            values.append((store_id, str(info['id']), created.isoformat()))
    if not values:
        return
    with closing(get_connection()) as conn:
        conn.executemany('INSERT INTO online_product_date_index (store_id,ozon_product_id,platform_created_at) '
                         'VALUES (?,?,?) ON CONFLICT(store_id,ozon_product_id) DO UPDATE SET '
                         'platform_created_at=excluded.platform_created_at', values)
        conn.commit()
