"""Opt-in per-shop polling. Only a complete, committed window advances its checkpoint."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import uuid

from db import execute, get_connection, query
from models.account import Store
from services.orders import synchronize, sync_lock, WindowTooLarge
from services.ozon_api import OzonAPIError
from services.task_cancellation import check_cancelled
from services.work_queue import shop_binding
from utils.security import decrypt_secret

DAY = timedelta(days=1)
SCHEMES = ('FBS', 'FBO')


def stamp(value):
    return value.astimezone(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def parse(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def settings(shop):
    from services.scheduler_service import _get_config
    plans = query('''SELECT scheme,enabled,through,last_check,last_count,last_error,last_repair,binding
                     FROM order_sync_plans WHERE store_id=? ORDER BY scheme''', (shop['id'],))
    for plan in plans:
        plan['changed'] = plan.pop('binding') != shop_binding(shop)
    config = _get_config('orders_sync')
    return dict(plans=plans, running=bool(config['enabled']), cron=config['cron'])


def configure(shop, schemes):
    if not isinstance(schemes, list) or any(item not in SCHEMES for item in schemes):
        raise ValueError('请选择 FBS 或 FBO')
    binding = shop_binding(shop)
    with closing(get_connection()) as conn, conn:
        for scheme in SCHEMES:
            conn.execute('''INSERT INTO order_sync_plans(store_id,scheme,enabled,binding,revision)
                            VALUES(?,?,?,?,?) ON CONFLICT(store_id,scheme) DO UPDATE SET
                            enabled=excluded.enabled, revision=excluded.revision, binding=excluded.binding,
                            through=CASE WHEN binding=excluded.binding THEN through END,
                            last_repair=CASE WHEN binding=excluded.binding THEN last_repair END,
                            last_check=CASE WHEN binding=excluded.binding THEN last_check END,
                            last_count=CASE WHEN binding=excluded.binding THEN last_count ELSE 0 END,
                            last_error=NULL''',
                         (shop['id'], scheme, int(scheme in schemes), binding, uuid.uuid4().hex))


class PlanChanged(Exception):
    pass


def _sync_one(plan, until):
    pk, scheme = plan['store_id'], plan['scheme']
    shop = Store.find_by_id(pk)
    if not shop or shop_binding(shop) != plan['binding']:
        raise ValueError('店铺授权主体变化，请重新保存同步设置')
    secret = decrypt_secret(shop.get('api_key'))
    if not secret or shop.get('auth_status') == 'disabled':
        raise ValueError('请检查店铺授权')
    client = shop.get('client_id') or shop['store_id']

    def check(*_):
        check_cancelled()
        if not query('SELECT 1 FROM order_sync_plans WHERE revision=? AND enabled=1', (plan['revision'],), one=True):
            raise PlanChanged()
        current = Store.find_by_id(pk)
        if not current or current['auth_status'] == 'disabled' or shop_binding(current) != plan['binding']:
            raise ValueError('店铺授权已变化，请重新检查')

    def pull(start, end):
        check()
        try:
            return synchronize(pk, client, secret, stamp(start), stamp(end), scheme, None, check,
                               before_commit=check)
        except WindowTooLarge:
            if end - start <= timedelta(minutes=1):
                raise
            mid = start + (end-start)/2
            return pull(start, mid) + pull(mid, end)

    # Backfill downtime in bounded chunks. The overlap covers delayed posting visibility.
    cursor = parse(plan['through']) if plan['through'] else until - 7 * DAY
    if cursor > until:
        raise ValueError('本机时间早于同步进度，请检查系统时钟')
    repair = not plan['last_repair'] or parse(plan['last_repair']).date() < until.date()
    start = cursor - timedelta(minutes=15) if plan['through'] else cursor
    if repair:
        start = min(start, until - 7 * DAY)
    count = 0
    for _ in range(4):
        if start >= until:
            break
        end = min(until, start + 7 * DAY)
        count += pull(start, end)
        check()
        execute('UPDATE order_sync_plans SET through=? WHERE revision=?', (stamp(end), plan['revision']))
        start = end
    if start >= until and repair:
        execute('UPDATE order_sync_plans SET last_repair=? WHERE revision=?', (stamp(until), plan['revision']))
    # Revisit one older, still-open posting day per run, prioritizing the stalest local sync.
    older = query("""SELECT date(placed) day FROM seller_postings
                     WHERE store_id=? AND scheme=? AND status NOT IN ('delivered','cancelled')
                     AND julianday(placed)<julianday(?) AND julianday(synced)<julianday(?)
                     ORDER BY julianday(synced) LIMIT 1""",
                  (pk, scheme, stamp(until-7*DAY), stamp(until-timedelta(hours=6))), one=True)
    if older and older['day']:
        day = parse(older['day']+'T00:00:00Z')
        count += pull(day, day + DAY)
    return count


def run(now=None):
    until = now or datetime.now(timezone.utc)
    plans = query('SELECT * FROM order_sync_plans WHERE enabled=1 ORDER BY last_check,store_id,scheme')
    if not plans:
        return dict(status='skipped', reason='请先在订单管理选择自动同步的店铺和履约方式')
    successes = total = busy = 0
    failed = []
    for plan in plans:
        check_cancelled()
        if not sync_lock.acquire(False):
            busy += 1
            continue
        count, error = 0, None
        try:
            count = _sync_one(plan, until)
            successes += 1
            total += count
        except PlanChanged:
            continue
        except Exception as exc:
            # Never persist upstream error bodies, shop secrets or raw payloads.
            error = ('平台请求失败，请检查授权和限流' if isinstance(exc, OzonAPIError)
                     else '同步未完成，请检查授权、时间与平台返回数据')
            failed.append(f"店铺 #{plan['store_id']} {plan['scheme']}")
        finally:
            sync_lock.release()
        execute('UPDATE order_sync_plans SET last_check=?,last_count=?,last_error=? WHERE revision=?',
                (stamp(until), count, error, plan['revision']))
    summary = f'完成 {successes} 个同步计划，读取 {total} 条，忙碌跳过 {busy} 个'
    if failed:
        raise RuntimeError(summary + '，下次自动补拉 ' + '、'.join(failed))
    if not successes:
        return dict(status='skipped', reason='同步进行中或设置已变化，下次自动补拉')
    return dict(status='success', summary=summary)
