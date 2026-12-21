"""Manual-only sales analytics: one upstream request, durable global admission control.

Reading snapshots never refreshes them. There is no scheduler, pagination or retry.
The global cooldown covers all stores/ranges/tabs and is reserved before networking.
"""
import json
import math
import sqlite3
import time
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime

from db import get_connection
from models.account import Store
from services.ozon_api import _call_ozon_api, OzonAPIError, OzonLocalRateLimitError
from services.sales_storage import save_daily
from utils.security import decrypt_secret

COOLDOWN_SECONDS = 300
RATE_LIMIT_SECONDS = 900
REPORT_TIMEZONE = timezone(timedelta(hours=3))
MAX_HISTORY_DAYS = 366
AMOUNT_BASIS = 'Ozon 分析报表卢布金额（RUB），人民币展示按系统配置汇率估算'


class SalesError(Exception):
    def __init__(self, message, code=400):
        super().__init__(message)
        self.code = code


def report_today():
    return datetime.now(REPORT_TIMEZONE).date()


def validate_range(date_from, date_to, *, for_sync=False):
    try:
        start, end = date.fromisoformat(date_from), date.fromisoformat(date_to)
    except (TypeError, ValueError):
        raise SalesError('请选择有效的起止日期')
    today = report_today()
    if start > end:
        raise SalesError('开始日期不能晚于结束日期')
    if end > today:
        raise SalesError('不支持未来日期')
    if for_sync:
        if (end - start).days >= 31:
            raise SalesError('每次同步仅支持 1 至 31 天；历史数据可按更长范围查看')
        if start < today - timedelta(days=89):
            raise SalesError('仅支持同步最近 90 天内的数据；更早的已保存数据可在本地查看')
    elif (end - start).days >= MAX_HISTORY_DAYS:
        raise SalesError(f'每次最多查看 {MAX_HISTORY_DAYS} 天，请缩小日期范围')
    return start.isoformat(), end.isoformat()


def sync_availability(start, end):
    try:
        validate_range(start, end, for_sync=True)
        return {'allowed': True, 'reason': ''}
    except SalesError as error:
        return {'allowed': False, 'reason': str(error)}


def get_store(store_pk):
    try:
        store = Store.find_by_id(int(store_pk))
    except (TypeError, ValueError):
        store = None
    if not store:
        raise SalesError('请先选择店铺')
    return store


def read_control():
    with closing(get_connection()) as conn:
        row = conn.execute('SELECT next_allowed_at FROM sales_sync_control WHERE id = 1').fetchone()
    next_allowed = row['next_allowed_at'] if row else 0
    return {'nextAllowedAt': next_allowed, 'cooldownSeconds': COOLDOWN_SECONDS,
            'retryAfterSeconds': max(0, math.ceil(next_allowed - time.time()))}


def _amount_display(conn):
    """Keep analytics amounts in RUB; prefer a local configured CNY estimate."""
    result = {'currency': 'RUB', 'displayCurrency': 'RUB',
              'exchangeRateCnyToRub': None, 'exchangeRateUpdatedAt': None}
    try:
        from services.exchange_rate_service import get_settings
        settings=get_settings(conn,required=False)
        rate = Decimal(str(settings['rate'])) if settings['rate'] is not None else Decimal('0')
        if rate.is_finite() and rate > 0 and math.isfinite(float(rate)) and float(rate) > 0:
            result.update(displayCurrency='CNY', exchangeRateCnyToRub=float(rate),
                          exchangeRateUpdatedAt=settings['updatedAt'])
    except (sqlite3.Error, InvalidOperation, TypeError, ValueError, OverflowError):
        pass  # Missing/broken rate configuration must not hide local sales history.
    return result


def read_histories(stores, date_from, date_to, *, include_daily=True):
    """One local query for all selected stores; missing dates remain unknown."""
    if not stores:
        return {}
    days = []
    current, last = date.fromisoformat(date_from), date.fromisoformat(date_to)
    while current <= last:
        days.append(current.isoformat())
        if current == last:
            break
        current += timedelta(days=1)
    saved = {store['id']: {} for store in stores}
    with closing(get_connection()) as conn:
        amount_display = _amount_display(conn)
        rows = conn.execute(
            'SELECT store_pk,report_date,revenue,ordered_units,synced_at FROM sales_daily '
            f'WHERE store_pk IN ({",".join("?" for _ in stores)}) AND report_date BETWEEN ? AND ?',
            (*saved, date_from, date_to)).fetchall()
    for row in rows:
        saved[row['store_pk']][row['report_date']] = row
    histories = {}
    for store in stores:
        by_day = saved[store['id']]
        missing_ranges = []
        for day in days:
            if day in by_day:
                continue
            if (missing_ranges and
                    (date.fromisoformat(day) - date.fromisoformat(missing_ranges[-1]['dateTo'])).days == 1):
                missing_ranges[-1]['dateTo'] = day
            else:
                missing_ranges.append({'dateFrom': day, 'dateTo': day})
        timestamps = [row['synced_at'] for row in by_day.values()]
        coverage = {'totalDays': len(days), 'savedDays': len(by_day), 'missingDays': len(days) - len(by_day),
                    'complete': len(by_day) == len(days), 'missingRanges': missing_ranges,
                    'oldestSyncedAt': min(timestamps) if timestamps else None}
        snapshot = None
        if by_day:
            revenue = sum((Decimal(row['revenue']) for row in by_day.values()), Decimal('0'))
            units = sum(row['ordered_units'] for row in by_day.values())
            snapshot = {'storeId': store['id'], 'storeName': store.get('alias') or store.get('store_id'),
                        'dateFrom': date_from, 'dateTo': date_to, 'amountBasis': AMOUNT_BASIS,
                        'revenue': float(revenue), 'orderedUnits': units,
                        'averageUnitPrice': float(revenue / units) if units else None,
                        'syncedAt': max(timestamps), 'coverage': coverage, **amount_display}
            if include_daily:
                snapshot['daily'] = [
                    {'date': day, 'revenue': float(Decimal(by_day[day]['revenue'])) if day in by_day else None,
                     'orderedUnits': by_day[day]['ordered_units'] if day in by_day else None,
                     'syncedAt': by_day[day]['synced_at'] if day in by_day else None,
                     'saved': day in by_day} for day in days]
        histories[store['id']] = {'snapshot': snapshot, 'coverage': coverage}
    return histories


def _reserve_sync():
    # The SQLite write transaction serializes competing workers, not just threads.
    with closing(get_connection()) as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT next_allowed_at FROM sales_sync_control WHERE id=1').fetchone()
        now = time.time()
        if row and row['next_allowed_at'] > now:
            raise SalesError(f'同步冷却中，请在 {math.ceil(row["next_allowed_at"] - now)} 秒后手动重试', 429)
        conn.execute('INSERT OR REPLACE INTO sales_sync_control (id,next_allowed_at) VALUES (1,?)',
                     (now + COOLDOWN_SECONDS,))
        conn.commit()


def _extend_cooldown(retry_after):
    now = time.time()
    delay = RATE_LIMIT_SECONDS
    try:
        seconds = float(retry_after)
        if math.isfinite(seconds):
            delay = max(delay, seconds)
    except (ValueError, TypeError):
        try:
            delay = max(delay, parsedate_to_datetime(str(retry_after)).timestamp() - now)
        except (ValueError, TypeError, OverflowError):
            pass
    with closing(get_connection()) as conn:
        conn.execute('UPDATE sales_sync_control SET next_allowed_at=MAX(next_allowed_at,?) WHERE id=1',
                     (now + delay,))
        conn.commit()


def _normalize_response(response, start, end):
    result = response.get('result') if isinstance(response, dict) else None
    if not isinstance(result, dict) or not isinstance(result.get('data'), list):
        raise SalesError('Ozon 返回的数据不完整，保留上次成功的数据', 502)
    by_day = {}
    for row in result['data']:
        try:
            dimensions, metrics = row['dimensions'], row['metrics']
            if len(dimensions) != 1 or len(metrics) != 2:
                raise ValueError()
            day = date.fromisoformat(dimensions[0]['id']).isoformat()
            revenue, units = (Decimal(str(value)) for value in metrics)
            if (not revenue.is_finite() or not units.is_finite() or revenue < 0 or units < 0
                    or not math.isfinite(float(revenue)) or units > 2**63 - 1
                    or units != units.to_integral_value() or day < start or day > end or day in by_day):
                raise ValueError()
            by_day[day] = (revenue, int(units))
        except (KeyError, TypeError, ValueError, InvalidOperation, OverflowError):
            raise SalesError('Ozon 销售数据格式异常，保留上次成功的数据', 502)
    daily = []
    current, last = date.fromisoformat(start), date.fromisoformat(end)
    total_revenue, total_units = Decimal('0'), 0
    while current <= last:
        day = current.isoformat()
        revenue, units = by_day.get(day, (Decimal('0'), 0))
        total_revenue += revenue
        total_units += units
        daily.append({'date': day, 'revenue': float(revenue), 'orderedUnits': units})
        current += timedelta(days=1)
    return {'daily': daily, 'revenue': float(total_revenue), 'orderedUnits': total_units,
            'averageUnitPrice': float(total_revenue / total_units) if total_units else None}


def sync_sales(store, start, end):
    start, end = validate_range(start, end, for_sync=True)
    if store.get('auth_status') != 'active':
        raise SalesError('店铺尚未授权，请先在店铺管理中完成授权')
    client_id = store.get('client_id') or store.get('store_id')
    api_key = decrypt_secret(store.get('api_key'))
    if not client_id or not api_key:
        raise SalesError('店铺 API 凭证不完整')
    _reserve_sync()
    try:
        # At most 31 day buckets: no offset loop or second request is needed.
        response = _call_ozon_api('/v1/analytics/data', {
            'date_from': start, 'date_to': end,
            'metrics': ['revenue', 'ordered_units'], 'dimension': ['day'],
            'filters': [], 'sort': [],
            'limit': 1000, 'offset': 0,
        }, client_id=str(client_id), api_key=api_key)
    except OzonLocalRateLimitError:
        raise SalesError('本地 Ozon 请求队列繁忙，本次请求尚未发送到平台；请按页面剩余冷却时间手动重试', 429)
    except OzonAPIError as error:
        if error.status_code == 429:
            _extend_cooldown(error.retry_after)
            raise SalesError('Ozon 返回 429，可能达到每分钟请求频率或每日额度；本次同步已停止，系统至少冷却 15 分钟。若每日额度已用完，冷却结束后仍可能无法同步', 429)
        if error.status_code in (401, 403):
            raise SalesError('Ozon 拒绝访问，请核对当前店铺的 API 分析权限与订阅范围', 403)
        raise SalesError('Ozon 请求失败或超时；未自动重试，保留上次成功的数据', 502)
    snapshot = _normalize_response(response, start, end)
    snapshot.update({'storeId': store['id'], 'storeName': store.get('alias') or store.get('store_id'),
                     'dateFrom': start, 'dateTo': end,
                     # Preserve RUB analytics values; never infer units from settlement currency.
                     'currency': 'RUB',
                     'amountBasis': AMOUNT_BASIS,
                     'syncedAt': datetime.now(timezone.utc).isoformat()})
    with closing(get_connection()) as conn:
        # Snapshot and daily observations commit together; failures retain both old versions.
        conn.execute('BEGIN IMMEDIATE')
        save_daily(conn, store['id'], snapshot['daily'], snapshot['syncedAt'])
        conn.execute('INSERT OR REPLACE INTO sales_snapshots (store_pk,date_from,date_to,payload) VALUES (?,?,?,?)',
                     (store['id'], start, end, json.dumps(snapshot, ensure_ascii=False, allow_nan=False)))
        conn.commit()
    return read_histories([store], start, end)[store['id']]['snapshot']
