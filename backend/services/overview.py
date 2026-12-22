"""Compact, permission-filtered local seller dashboard. No platform requests."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json

from db import get_connection
from services.orders import settlement
from utils.store_scope import local_filter

ACTIONABLE = """p.scheme='FBS' AND p.status IN
    ('awaiting_approve','awaiting_verification','awaiting_packaging','awaiting_deliver','arbitration')"""
LOW_STOCK = """status IN ('onsale','ready') AND stock BETWEEN 0 AND
    coalesce((SELECT threshold FROM sku_rules r WHERE r.store_id=online_products.store_id
    AND r.offer=coalesce(nullif(online_products.ozon_offer_id,''),online_products.sku)),5)"""
BEIJING = timezone(timedelta(hours=8))


def _earnings(conn, where, args):
    today = datetime.now(BEIJING).date()
    days = {(today - timedelta(days=i)).isoformat(): dict(confirmed=0, pending=0, loss=0, profit=None)
            for i in reversed(range(7))}
    # A posting belongs to one day, even when several charges/refunds arrived on different days.
    sql = f"""WITH recent AS (
                SELECT store_id,posting,max(date(occurred,'+8 hours')) day
                FROM seller_transactions WHERE occurred>=? AND posting<>''
                GROUP BY store_id,posting)
              SELECT p.status,p.costs,r.day,
                (SELECT json_group_array(json_object('operation',t.operation,'amount',t.amount,'currency',t.currency))
                 FROM seller_transactions t WHERE t.store_id=p.store_id AND t.posting=p.posting) entries
              FROM recent r JOIN seller_postings p ON r.store_id=p.store_id AND r.posting=p.posting
              WHERE {where}"""
    for row in conn.execute(sql, [(today - timedelta(days=8)).isoformat(), *args]):
        if row['day'] not in days:
            continue
        stats = days[row['day']]
        value = settlement(row, json.loads(row['entries']))['profit']
        if value is None:
            stats['pending'] += 1
        else:
            stats['confirmed'] += 1
            stats['loss'] += int(Decimal(value) < 0)
            stats['profit'] = str(Decimal(stats['profit'] or 0) + Decimal(value))
    return [dict(day=day, **stats) for day, stats in days.items()]


def overview(permissions, selected):
    scope, args = local_filter('p.store_id')
    where = scope or '1=1'
    if selected:
        where += ' AND p.store_id=?'
        args.append(selected)
    data = {}
    with closing(get_connection()) as conn:
        conn.execute('BEGIN')
        if 'finance.read' in permissions:
            data['earnings'] = _earnings(conn, where, args)
        if 'orders.read' in permissions:
            orders = f""" FROM seller_postings p JOIN stores s ON s.id=p.store_id
                           WHERE {where} AND {ACTIONABLE}"""
            overdue = "julianday(p.deadline)<julianday('now')"
            data['orders'] = dict(conn.execute(
                f"SELECT count(*) total,coalesce(sum({overdue}),0) overdue" + orders, args).fetchone())
            data['orders']['list'] = [dict(r) for r in conn.execute(
                f"""SELECT p.posting,p.deadline,p.status,p.synced,s.alias,{overdue} overdue""" + orders +
                " ORDER BY julianday(p.deadline) IS NULL,julianday(p.deadline),p.id LIMIT 5", args)]
        if 'online.read' in permissions:
            stock = f""" FROM online_products p JOIN stores s ON s.id=p.store_id
                          WHERE {where} AND {LOW_STOCK.replace('online_products.', 'p.')}"""
            data['stock'] = dict(conn.execute(
                "SELECT count(*) total,coalesce(sum(stock=0),0) empty" + stock, args).fetchone())
            data['stock']['list'] = [dict(r) for r in conn.execute(
                """SELECT p.id,p.title,p.stock,p.last_synced_at synced,s.alias,
                   coalesce(nullif(p.ozon_offer_id,''),nullif(p.sku,''),p.product_id) code""" + stock +
                " ORDER BY p.stock,p.id LIMIT 5", args)]
    return data
