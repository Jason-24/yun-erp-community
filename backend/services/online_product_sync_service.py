"""Manual online inventory sync with durable progress and no automatic retries."""
import json
import math
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from db import get_connection
from models.online_product import OnlineProduct, from_ozon_info
from services.online_product_diagnostics import enrich_update_diagnostics
from services.online_product_dates import sync_scope, known_dates, save_dates, in_scope, platform_time
from services.ozon_api import (
    OzonAPIError, list_products, get_product_info_list,
    get_product_content_ratings, observe_api_calls,
)

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='online-sync')


class SyncRejected(Exception):
    def __init__(self, message, code, run=None):
        super().__init__(message)
        self.code, self.run = code, run


def _now():
    return datetime.now(timezone.utc).isoformat()


def _save(run):
    with closing(get_connection()) as conn:
        conn.execute('UPDATE online_product_sync_runs SET status=?,payload=? WHERE id=?',
                     (run['status'], json.dumps(run, ensure_ascii=False), run['id']))
        conn.commit()


def _event(run, message, level='info'):
    run['events'].append({'at': _now(), 'level': level, 'message': message})
    run['events'] = run['events'][-100:]
    run['message'] = message


def read_runs(limit=10):
    with closing(get_connection()) as conn:
        rows = conn.execute('SELECT payload FROM online_product_sync_runs ORDER BY rowid DESC LIMIT ?',
                            (limit,)).fetchall()
        active = conn.execute("SELECT payload FROM online_product_sync_runs WHERE status IN ('queued','running')").fetchone()
        # A 429 cooldown remains valid even when it has moved outside the history page.
        cooling = conn.execute("SELECT payload FROM online_product_sync_runs WHERE status='rate_limited' ORDER BY rowid DESC LIMIT 1").fetchone()
    return {'runs': [json.loads(row['payload']) for row in rows],
            'active': json.loads(active['payload']) if active else None,
            'dateRangeSupported': True,
            'dateBackfillSupported': True,
            'nextAllowedAt': json.loads(cooling['payload']).get('retryAt', 0) if cooling else 0}


def recover_interrupted_runs():
    """Called once at application startup (this app runs as one backend process)."""
    with closing(get_connection()) as conn:
        conn.execute('BEGIN IMMEDIATE')
        rows = conn.execute("SELECT payload FROM online_product_sync_runs WHERE status IN ('queued','running')").fetchall()
        for row in rows:
            run = json.loads(row['payload'])
            run.update(status='interrupted', finishedAt=_now(), waiting=False)
            _event(run, '后端重启，同步已中断；已保存的商品保留，请手动重新同步。', 'warning')
            conn.execute('UPDATE online_product_sync_runs SET status=?,payload=? WHERE id=?',
                         (run['status'], json.dumps(run, ensure_ascii=False), run['id']))
        conn.commit()


def start_sync(app, credentials, status_filter=None, limit=None, *, mode='full', date_from=None, date_to=None):
    client_id, api_key, store_name, store_pk = credentials
    if not client_id or not api_key or not store_pk:
        raise SyncRejected('未配置 Ozon API 凭证，请先在店铺管理中完成授权', 401)
    try:
        scope = sync_scope(mode, date_from, date_to)
    except ValueError as error:
        raise SyncRejected(str(error), 400)
    run = {**scope, 'id': uuid.uuid4().hex, 'status': 'queued', 'storeId': store_pk, 'storeName': store_name,
           'startedAt': _now(), 'finishedAt': None, 'stage': 'queued', 'total': None,
           'listed': 0, 'processed': 0, 'synced': 0, 'inserted': 0, 'updated': 0,
           'failed': 0, 'orphanDeleted': 0, 'batch': 0, 'batches': 0,
           'skipped': 0, 'dateUnknown': 0, 'dateIndexPending': 0,
           'requests': 0, 'rateLimitCount': 0, 'localWaitCount': 0, 'localWaitSeconds': 0,
           'lastHttpStatus': None, 'lastEndpoint': '', 'waiting': False,
           'warnings': 0, 'retryAt': 0, 'events': [], 'message': '等待后台开始同步'}
    with closing(get_connection()) as conn:
        conn.execute('BEGIN IMMEDIATE')
        active = conn.execute("SELECT payload FROM online_product_sync_runs WHERE status IN ('queued','running')").fetchone()
        if active:
            raise SyncRejected('已有店铺商品同步任务正在执行', 409, json.loads(active['payload']))
        cooling = conn.execute("SELECT payload FROM online_product_sync_runs WHERE status='rate_limited' ORDER BY rowid DESC LIMIT 1").fetchone()
        if cooling:
            old = json.loads(cooling['payload'])
            if old.get('retryAt', 0) > time.time():
                raise SyncRejected('上次同步触发限流，冷却结束后请手动重试', 429, old)
        conn.execute('INSERT INTO online_product_sync_runs (id,status,payload) VALUES (?,?,?)',
                     (run['id'], run['status'], json.dumps(run, ensure_ascii=False)))
        conn.commit()
    try:
        # Deserialize a copy so the response cannot race mutations in the worker.
        _executor.submit(_worker, app, json.loads(json.dumps(run)), client_id, api_key, status_filter, limit)
    except Exception:
        run.update(status='failed', finishedAt=_now())
        _event(run, '后台任务启动失败，请手动重试。', 'error')
        _save(run)
        raise SyncRejected(run['message'], 503, run)
    return run


def _retry_delay(header):
    try:
        seconds = float(header)
        return max(900, seconds) if math.isfinite(seconds) else 900
    except (TypeError, ValueError):
        try:
            return max(900, parsedate_to_datetime(str(header)).timestamp() - time.time())
        except (TypeError, ValueError, OverflowError):
            return 900


def _worker(app, run, client_id, api_key, status_filter, limit):
    with app.app_context():
        def observe(event, **details):
            run['lastEndpoint'] = details['endpoint']
            if event == 'waiting':
                run['waiting'] = True
            elif event == 'admitted':
                run['waiting'] = False
                if details['wait_seconds'] > .1:
                    run['localWaitCount'] += 1
                    run['localWaitSeconds'] = round(run['localWaitSeconds'] + details['wait_seconds'], 2)
            elif event == 'local_timeout':
                run['limitSource'] = 'local'
                run['waiting'] = False
            elif event == 'request':
                run['requests'] += 1
            elif event == 'response':
                run['lastHttpStatus'] = details['status']
                if details['status'] == 429:
                    run['rateLimitCount'] += 1
                    run['limitSource'] = 'ozon'
            _save(run)

        run.update(status='running', stage='dates' if run.get('mode') == 'dates_only' else 'listing')
        _event(run, '正在核对本地缺少上架日期的商品' if run.get('mode') == 'dates_only' else '正在分页读取店铺商品列表')
        _save(run)
        try:
            with observe_api_calls(observe):
                if run.get('mode') == 'dates_only':
                    _backfill_creation_dates(run, client_id, api_key, limit)
                else:
                    _sync_inventory(run, client_id, api_key, status_filter, limit)
            run['status'] = 'partial' if run['failed'] or run['warnings'] else 'success'
            if run.get('mode') == 'dates_only':
                _event(run, f"上架时间补齐结束：已保存 {run['synced']} 个平台日期，未返回日期 {run['dateUnknown']} 个，失败 {run['failed']} 个。")
            elif run.get('mode') == 'created_range':
                _event(run, f"日期范围同步结束：{run['dateFrom']} — {run['dateTo']}，已保存 {run['synced']} 个商品，跳过范围外 {run['skipped']} 个，日期未确认 {run['dateUnknown']} 个，失败 {run['failed']}。")
            else:
                _event(run, f"同步结束：已保存 {run['synced']} / {run['total']} 个商品，失败 {run['failed']}，告警 {run['warnings']}。")
        except OzonAPIError as error:
            if error.status_code == 429:
                source = run.get('limitSource', 'ozon')
                if source == 'ozon' and not run['rateLimitCount']:
                    run['rateLimitCount'] = 1
                run.update(status='rate_limited', retryAt=time.time() + _retry_delay(error.retry_after), limitSource=source)
                label = 'Ozon 返回 429' if source == 'ozon' else '本地请求队列等待超时（未收到 Ozon 429）'
                saved_label = '个平台日期' if run.get('mode') == 'dates_only' else '个商品'
                _event(run, f"{label}，已停止后续请求；已保存 {run['synced']} {saved_label}，至少冷却 15 分钟，不自动重试。", 'warning')
            else:
                run['status'] = 'failed'
                _event(run, f'同步停止：{error.message}；已入库商品保留。', 'error')
        except Exception:
            run['status'] = 'failed'
            app.logger.exception('Online inventory sync failed: %s', run['id'])
            _event(run, '同步发生内部错误，已保存的商品保留，请检查后端日志。', 'error')
        finally:
            run.update(finishedAt=_now(), waiting=False)
            _save(run)


def _backfill_creation_dates(run, client_id, api_key, limit=None):
    """Read only missing dates for locally known IDs; never upsert product fields."""
    with closing(get_connection()) as conn:
        rows = conn.execute("SELECT ozon_product_id FROM online_products WHERE store_id=? "
                            "AND ozon_product_id IS NOT NULL AND ozon_product_id<>'' ORDER BY id",
                            (run['storeId'],)).fetchall()
    ids = list(dict.fromkeys(str(row['ozon_product_id']) for row in rows))
    dates = known_dates(run['storeId'])
    missing = [pid for pid in ids if platform_time(dates.get(pid)) is None]
    selected = missing[:limit] if limit else missing
    run.update(listed=len(ids), total=len(selected), skipped=len(ids) - len(missing),
               dateIndexPending=len(selected), batches=math.ceil(len(selected) / 100), stage='dates')
    _save(run)
    for offset in range(0, len(selected), 100):
        batch = selected[offset:offset + 100]
        run['batch'] += 1
        _event(run, f"正在补齐第 {run['batch']} / {run['batches']} 批上架日期（只保存平台日期）")
        _save(run)
        try:
            infos = get_product_info_list(batch, client_id=client_id, api_key=api_key)
        except OzonAPIError as error:
            if error.status_code in (401, 403, 429):
                raise
            run['failed'] += len(batch)
            run['processed'] += len(batch)
            _event(run, f'本批日期读取失败：{error.message}', 'error')
            _save(run)
            continue
        if not isinstance(infos, list):
            raise OzonAPIError('平台日期响应格式无效，已停止补齐', 502)
        by_id = {str(info.get('id')): info for info in infos
                 if isinstance(info, dict) and str(info.get('id')) in batch}
        save_dates(run['storeId'], list(by_id.values()))
        for pid in batch:
            if pid not in by_id:
                run['failed'] += 1
            elif platform_time(by_id[pid].get('created_at')) is None:
                run['dateUnknown'] += 1
                run['warnings'] += 1
            else:
                run['synced'] += 1
            run['processed'] += 1
        _save(run)
    run['stage'] = 'finished'


def _sync_inventory(run, client_id, api_key, status_filter, limit):
    credentials = {'client_id': client_id, 'api_key': api_key}
    items_by_id = {}
    # ALL 不应被当作「包含归档」的保证；单独分页读取归档分区后按商品 ID 去重。
    for visibility in ([status_filter] if status_filter else [None, 'ARCHIVED']):
        cursor, seen_cursors, partition_ids = '', set(), set()
        while True:
            response = list_products(status_filter=visibility, last_id=cursor, limit=500, **credentials)
            result = response.get('result')
            if not isinstance(result, dict) or not isinstance(result.get('items'), list):
                raise OzonAPIError('商品列表响应不完整，已停止同步且不清理本地商品', 502)
            for item in result['items']:
                if not isinstance(item, dict) or not item.get('product_id'):
                    raise OzonAPIError('商品列表包含无效记录，已停止同步且不清理本地商品', 502)
                product_id = str(item['product_id'])
                partition_ids.add(product_id)
                items_by_id[product_id] = {**item, **({'archived': True} if visibility == 'ARCHIVED' else {})}
            run['listed'] = len(items_by_id)
            _event(run, f"已读取 {run['listed']} 个商品 ID，正在核对{'归档' if visibility == 'ARCHIVED' else '非归档'}列表")
            _save(run)
            next_cursor = result.get('last_id') or ''
            reported_total = result.get('total')
            if not result['items'] or not next_cursor:
                if reported_total is not None and int(reported_total) > len(partition_ids):
                    raise OzonAPIError('商品列表尚未完整返回，已停止同步且不清理本地商品', 502)
                break
            if next_cursor in seen_cursors:
                raise OzonAPIError('商品列表分页游标重复，已停止同步且不清理本地商品', 502)
            seen_cursors.add(next_cursor)
            cursor = next_cursor

    ids = list(items_by_id)
    ranged = run.get('mode') == 'created_range'
    dates = known_dates(run['storeId']) if ranged else {}
    def range_match(info):
        return in_scope(info.get('created_at') or dates.get(str(info.get('id'))), run)
    selected_ids = ids
    if ranged:
        selected_ids = [pid for pid in ids if in_scope(dates.get(pid), run) is not False]
        run['skipped'] = len(ids) - len(selected_ids)
        run['dateIndexPending'] = sum(in_scope(dates.get(pid), run) is None for pid in selected_ids)
        _event(run, f"已核对 {len(ids)} 个商品 ID；需补平台日期 {run['dateIndexPending']} 个，跳过范围外详情 {run['skipped']} 个。")
    selected_ids = selected_ids[:limit] if limit else selected_ids
    run.update(total=len(selected_ids), stage='details', batches=math.ceil(len(selected_ids) / 100))
    _save(run)
    for offset in range(0, len(selected_ids), 100):
        batch = selected_ids[offset:offset + 100]
        run['batch'] += 1
        _event(run, f"正在获取第 {run['batch']} / {run['batches']} 批商品详情及评分")
        _save(run)
        try:
            infos = get_product_info_list(batch, **credentials)
        except OzonAPIError as error:
            if error.status_code in (401, 403, 429):
                raise
            run['failed'] += len(batch)
            run['processed'] += len(batch)
            _event(run, f"第 {run['batch']} 批详情失败：{error.message}", 'error')
            _save(run)
            continue
        if not isinstance(infos, list):
            raise OzonAPIError('商品详情格式无效', 502)
        # Never accept an unrelated response row into this shop's date index.
        infos = [info for info in infos if isinstance(info, dict) and str(info.get('id')) in batch]
        save_dates(run['storeId'], infos)
        eligible_infos = infos if not ranged else [info for info in infos if range_match(info) is True]
        ratings, rating_error = {}, None
        try:
            skus = [info.get('sku') for info in eligible_infos if info.get('sku')]
            if skus:
                ratings = {str(row.get('sku')): row for row in get_product_content_ratings(skus, **credentials)}
        except OzonAPIError as error:
            rating_error = error
            run['warnings'] += 1
            _event(run, f'内容评分读取失败：{error.message}，本批商品详情仍会保存。', 'warning')

        by_id = {str(info.get('id')): info for info in infos if isinstance(info, dict)}
        for product_id in batch:
            info = by_id.get(product_id)
            if not info:
                run['failed'] += 1
                _event(run, f'商品 {product_id} 未返回详情，保留本地原数据。', 'error')
            elif ranged and range_match(info) is not True:
                if range_match(info) is None:
                    run['dateUnknown'] += 1
                    run['warnings'] += 1
                    _event(run, f'商品 {product_id} 未返回有效的平台创建日期，未纳入日期范围，也未覆盖本地数据。', 'warning')
                else:
                    run['skipped'] += 1
            else:
                try:
                    info = dict(info)
                    info.update({k: v for k, v in items_by_id[product_id].items()
                                 if k not in ('product_id', 'offer_id') and v not in (None, '')})
                    rating = ratings.get(str(info.get('sku')))
                    if rating and rating.get('rating', rating.get('score')) is not None:
                        info['content_rating'] = rating.get('rating', rating.get('score'))
                    local = from_ozon_info(info, store_name=run['storeName'], store_id=run['storeId'])
                    existing = OnlineProduct.find_by_ozon_product_id(local['ozon_product_id'], run['storeId'])
                    stock_feedback = ((existing or {}).get('ozonDiagnostics') or {}).get('stockUpdate')
                    if stock_feedback:
                        diagnostics = json.loads(local.get('ozon_diagnostics') or '{}')
                        diagnostics['stockUpdate'] = stock_feedback
                        local['ozon_diagnostics'] = json.dumps(diagnostics, ensure_ascii=False)
                    if not (rating_error and rating_error.status_code in (401, 403, 429)):
                        enrich_update_diagnostics(local, existing, client_id, api_key)
                    diagnostic_error = local.pop('_diagnostics_api_error', None)
                    # An unavailable optional rating must not erase the last known score.
                    if local.get('content_score') is None:
                        local.pop('content_score', None)
                    OnlineProduct.upsert(local)
                    run['updated' if existing else 'inserted'] += 1
                    run['synced'] += 1
                    if diagnostic_error:
                        run['warnings'] += 1
                        _event(run, f'商品 {product_id} 的更新原因读取失败：{diagnostic_error.message}', 'warning')
                        rating_error = diagnostic_error
                except Exception:
                    run['failed'] += 1
                    _event(run, f'商品 {product_id} 保存失败，保留其他已入库商品。', 'error')
            run['processed'] += 1
            if run['processed'] % 10 == 0:
                _save(run)
        _save(run)
        # Stop even if the optional rating endpoint is throttled; save already-fetched details first.
        if rating_error and rating_error.status_code in (401, 403, 429):
            raise rating_error

    # Only a complete, unrestricted, error-free sync may remove orphan rows.
    if not ranged and not status_filter and not limit and not run['failed'] and not run['warnings']:
        run['stage'] = 'cleanup'
        _event(run, '商品已入库，正在核对店铺残留记录')
        _save(run)
        run['orphanDeleted'] = OnlineProduct.cleanup_orphans(ids, store_id=run['storeId'])
    run['stage'] = 'finished'
