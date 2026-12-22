"""Business inbox built from local alerts with per-account read and archive marks."""
from contextlib import closing

from flask import Blueprint, request, current_app, g

from db import get_connection
from services.overview import ACTIONABLE, LOW_STOCK
from services.work_queue import KINDS
from utils.store_scope import business_filter, local_filter
from utils.response import handle_errors, success_response, error_response

messages_bp = Blueprint('messages', __name__)


def _feed(store):
    scope, args = local_filter('s.id')
    condition = scope or '1=1'
    if store:
        condition += ' AND s.id=?'
        args.append(store)
    sources = []
    if 'orders.read' in g.permissions:
        sources.append(f"""SELECT 'order:'||p.id||':'||p.status||':'||p.deadline||':'||
                    (julianday(p.deadline)<julianday('now')),p.store_id,'orders',
                    CASE WHEN julianday(p.deadline)<julianday('now') THEN '发货已超时' ELSE '24 小时内需发货' END,
                    p.posting,p.deadline,p.posting FROM seller_postings p
                    WHERE {ACTIONABLE} AND julianday(p.deadline)<=julianday('now','+1 day')""")
    if 'online.read' in g.permissions:
        sources.append(f"""SELECT 'stock:'||id||':'||stock,store_id,'stock',
                    CASE WHEN stock=0 THEN '商品缺货' ELSE '低库存提醒' END,
                    coalesce(nullif(title,''),ozon_offer_id)||' · 剩余 '||stock||' 件',datetime(updated_at,'utc'),
                    coalesce(nullif(ozon_offer_id,''),nullif(sku,''),title) FROM online_products WHERE {LOW_STOCK}""")
        sources.append("""SELECT 'online:'||id,cast(json_extract(payload,'$.storeId') AS INTEGER),'sync',
                    '在线商品同步异常','请在任务中心核对同步结果',
                    coalesce(json_extract(payload,'$.finishedAt'),json_extract(payload,'$.startedAt')),''
                    FROM online_product_sync_runs WHERE status IN ('failed','partial','interrupted')
                    AND julianday(coalesce(json_extract(payload,'$.finishedAt'),json_extract(payload,'$.startedAt')))
                        >=julianday('now','-30 days')""")
    if 'publish.read' in g.permissions:
        sources.append("""SELECT 'publish:'||r.id||':'||r.updated_at,s.id,'publish','上架异常',
                    coalesce(nullif(json_extract(r.data,'$.title'),''),r.product_id),r.updated_at,r.id
                    FROM publish_records r JOIN stores s ON s.store_id=cast(json_extract(r.data,'$.storeId') AS TEXT)
                    WHERE r.status IN ('failed','published_with_errors')""")
    if 'orders.sync' in g.permissions:
        sources.append("""SELECT 'auto:'||revision||':'||last_check,store_id,'sync',scheme||' 订单自动同步失败',
                    last_error,last_check,'orders' FROM order_sync_plans WHERE enabled=1 AND last_error IS NOT NULL""")
    kinds = [kind for kind, (_, grant) in KINDS.items() if grant in g.permissions]
    if kinds:
        names = ' '.join("WHEN '"+k+"' THEN '"+KINDS[k][0]+"'" for k in kinds)
        sources.append(f"""SELECT 'batch:'||id||':'||status||':'||updated,store_id,'tasks',
                    CASE kind {names} END || CASE status WHEN 'success' THEN '完成' WHEN 'paused' THEN '暂停'
                    WHEN 'failed' THEN '失败' ELSE '需复核' END,
                    '任务 '||substr(id,1,8)||' · 点击查看处理结果',updated,id
                    FROM work_batches WHERE kind IN ({','.join('?' for _ in kinds)})
                    AND status IN ('failed','partial','paused','success')
                    AND julianday(updated)>=julianday('now','-30 days')
                    AND (owner=? OR ?=1)""")
        args.extend([*kinds, g.user['id'], int('admin.manage' in g.permissions)])
    if not sources:
        sources.append("SELECT '',0,'','','','','' WHERE 0")
    args.append(g.user['id'])
    return f"""WITH shops AS (SELECT s.id,s.alias FROM stores s WHERE s.notify_on=1 AND {condition}),
                events(key,store_id,kind,title,body,stamp,target) AS ({' UNION ALL '.join(sources)}),
                inbox AS (SELECT e.*,s.alias,coalesce(m.is_read,0) seen,coalesce(m.archived,0) archived
                          FROM events e JOIN shops s ON e.store_id=s.id
                          LEFT JOIN message_marks m ON m.event_key=e.key AND m.account_id=?) """, args


def _filters(data):
    category = data.get('kind')
    if category and category not in ('orders','stock','publish','sync','tasks'):
        raise ValueError('消息类别无效')
    return (' AND kind=?', [category]) if category else ('', [])


def _running_tasks(conn, store):
    total = 0
    scope, args = local_filter('s.id')
    condition = scope or '1=1'
    if store:
        condition += ' AND s.id=?'
        args.append(store)
    kinds = [kind for kind, (_, grant) in KINDS.items() if grant in g.permissions]
    if kinds:
        q = f"""SELECT count(*) FROM work_batches b JOIN stores s ON s.id=b.store_id
                WHERE {condition} AND b.kind IN ({','.join('?' for _ in kinds)})
                AND b.status IN ('queued','running') AND (b.owner=? OR ?=1)"""
        total += conn.execute(q, [*args, *kinds, g.user['id'], int('admin.manage' in g.permissions)]).fetchone()[0]
    if 'online.read' in g.permissions:
        q = f"""SELECT count(*) FROM online_product_sync_runs r
                JOIN stores s ON s.id=CAST(json_extract(r.payload,'$.storeId') AS INTEGER)
                WHERE {condition} AND r.status IN ('queued','running')"""
        total += conn.execute(q, args).fetchone()[0]
    if 'publish.read' in g.permissions:
        b_scope, b_args = business_filter('publish_tasks')
        where = "t.status IN ('pending','processing')"
        if b_scope:
            where += ' AND ' + b_scope
        if store:
            where += " AND CAST(json_extract(t.data,'$.storeId') AS TEXT)=(SELECT store_id FROM stores WHERE id=?)"
            b_args.append(store)
        total += conn.execute(f'SELECT count(*) FROM publish_tasks t WHERE {where}', b_args).fetchone()[0]
    if 'admin.manage' in g.permissions and not store:
        from services.scheduler_service import running_job_count
        total += running_job_count()
    return total


@messages_bp.get('/messages')
@handle_errors
def messages():
    if current_app.config.get('DEMO_MODE'):
        return success_response(dict(unread=0, total=0, list=[], runningTasks=0))
    prefix, args = _feed(request.args.get('storeId'))
    category, params = _filters(request.args)
    view = request.args.get('view', 'all')
    match = {'all':'archived=0', 'unread':'archived=0 AND seen=0', 'archive':'archived=1'}.get(view)
    if not match:
        raise ValueError('消息筛选条件无效')
    page = max(1, int(request.args.get('page', 1)))
    with closing(get_connection()) as conn:
        conn.execute('BEGIN')
        running = _running_tasks(conn, request.args.get('storeId'))
        if request.args.get('countOnly') == '1':
            count = conn.execute(prefix+'SELECT count(*) FROM inbox WHERE seen=0 AND archived=0', args).fetchone()[0]
            return success_response(dict(unread=count, runningTasks=running))
        counts = conn.execute(prefix+f"""SELECT count(*) FILTER (WHERE seen=0 AND archived=0) unread,
                             count(*) FILTER (WHERE {match}{category}) total FROM inbox""", [*args,*params]).fetchone()
        rows = conn.execute(prefix+f"""SELECT * FROM inbox WHERE {match}{category}
                            ORDER BY seen, CASE WHEN kind='orders' THEN 0 ELSE 1 END,
                                     CASE WHEN kind='orders' THEN julianday(stamp) END,
                                     julianday(stamp) DESC,key LIMIT 20 OFFSET ?""",
                            [*args,*params,(page-1)*20])
        return success_response(dict(**dict(counts), runningTasks=running, list=[dict(row) for row in rows]))


@messages_bp.post('/messages')
@handle_errors
def change_messages():
    if current_app.config.get('DEMO_MODE'):
        return error_response('演示模式仅供浏览', 403)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get('action') not in ('read','unread','archive','restore','readAll'):
        raise ValueError('请选择有效的消息操作')
    action = data['action']
    prefix, args = _feed(data.get('storeId'))
    category, params = _filters(data)
    if action == 'readAll':
        match = 'seen=0 AND archived=0' + category
    else:
        if not isinstance(data.get('key'), str):
            raise ValueError('缺少消息编号')
        match, params = 'key=?', [data['key']]
    with closing(get_connection()) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute(prefix+f"""INSERT INTO message_marks(account_id,event_key,is_read,archived)
                    SELECT ?,key,?,? FROM inbox WHERE {match}
                    ON CONFLICT(account_id,event_key) DO UPDATE SET
                    is_read=excluded.is_read,archived=excluded.archived""",
                     [*args,g.user['id'],int(action!='unread'),int(action=='archive'),*params])
        count = conn.execute('SELECT changes()').fetchone()[0]
        if not count and action!='readAll':
            return error_response('消息已处理或不可访问', 404)
        g.audit_detail = f'{action} · {count} 条'
    return success_response(dict(count=count))
