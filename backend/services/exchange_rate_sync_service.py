"""Fetch CNY→RUB with bounded retries; only persist a validated, complete quote."""
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from email.utils import parsedate_to_datetime

import requests

from config import Config
from services.exchange_rate_service import get_settings, update_rate, validate_rate
from services.task_cancellation import check_cancelled, current_event


API_URL = 'https://cn.apihz.cn/api/jinrong/huilv.php'
RETRY_DELAYS = (60, 120)
MAX_RETRY_DELAY = 300


class QuoteError(RuntimeError):
    def __init__(self, message, retryable=False, retry_after=0):
        super().__init__(message)
        self.retryable = retryable
        self.retry_after = retry_after


def _wait_before_retry(seconds):
    # Stop requests must interrupt the backoff as well as prevent the next HTTP call.
    check_cancelled()
    event = current_event()
    if event is not None:
        event.wait(seconds)
    else:
        time.sleep(seconds)
    check_cancelled()


def _retry_after(response):
    value = response.headers.get('Retry-After', '')
    try:
        seconds = float(value)
        if 0 <= seconds < float('inf'):
            return seconds
    except (TypeError, ValueError):
        pass
    try:
        stamp = parsedate_to_datetime(value)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return max(0, (stamp - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return 0


def _fetch_rate():
    try:
        response = requests.get(API_URL, params={
            'id': Config.EXCHANGE_RATE_API_ID, 'key': Config.EXCHANGE_RATE_API_KEY,
            'from': 'CNY', 'to': 'RUB', 'money': 1,
        }, timeout=(5, 20))
    except requests.RequestException:
        # Request exception messages may contain the full URL, including the key.
        raise QuoteError('汇率接口连接失败或超时', retryable=True) from None
    try:
        check_cancelled()
        if response.status_code == 429 or 500 <= response.status_code < 600:
            message = '汇率接口限流' if response.status_code == 429 else '汇率接口暂时不可用'
            raise QuoteError(message, retryable=True, retry_after=_retry_after(response))
        if response.status_code != 200:
            raise QuoteError(f'汇率接口 HTTP {response.status_code}')
        try:
            payload = response.json()
        except ValueError:
            raise QuoteError('汇率接口未返回有效 JSON', retryable=True) from None
        if not isinstance(payload, dict):
            raise QuoteError('汇率接口返回格式无效')
        if payload.get('code') not in (200, '200'):
            message = str(payload.get('msg') or payload.get('message') or '').lower()
            limited = payload.get('code') in (429, '429') or any(word in message for word in (
                '频', '限流', '上限', '限制', '稍后', '繁忙', 'too many', 'rate limit', 'quota',
            ))
            if limited:
                raise QuoteError('汇率接口限流或繁忙', retryable=True, retry_after=_retry_after(response))
            raise QuoteError('汇率接口查询失败，请检查 API ID、KEY 或接口状态')
        if payload.get('from') != 'CNY' or payload.get('to') != 'RUB':
            raise QuoteError('汇率接口返回的币种方向不是 CNY→RUB')
        try:
            value = payload.get('rate')
            if isinstance(value, bool):
                raise ValueError()
            rate = Decimal(str(value))
            if not rate.is_finite() or not 0 < rate <= Decimal('1000000'):
                raise ValueError()
            rate = rate.quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP)
            return validate_rate(rate)
        except (InvalidOperation, TypeError, ValueError):
            raise QuoteError('汇率接口返回的汇率无效') from None
    finally:
        response.close()


def sync_exchange_rate():
    """At most three requests, backing off 60/120s; never clear the previous rate."""
    check_cancelled()
    previous = get_settings(required=False)
    if not Config.EXCHANGE_RATE_API_ID or not Config.EXCHANGE_RATE_API_KEY:
        raise ValueError('请配置 EXCHANGE_RATE_API_ID 和 EXCHANGE_RATE_API_KEY')
    for attempt in range(len(RETRY_DELAYS) + 1):
        check_cancelled()
        try:
            rate = _fetch_rate()
        except QuoteError as exc:
            if not exc.retryable or attempt == len(RETRY_DELAYS) or exc.retry_after > MAX_RETRY_DELAY:
                raise RuntimeError(f'{exc}；已保留原汇率，下次执行时再查询（本次请求 {attempt + 1} 次）') from None
            _wait_before_retry(max(RETRY_DELAYS[attempt], exc.retry_after))
            continue
        check_cancelled()
        # A manual edit during a slow/retried fetch takes precedence over this quote.
        settings = update_rate(rate, expected_revision=previous['revision'])
        return {
            'status': 'success',
            'rate': settings['rate'],
            'revision': settings['revision'],
            'changed': settings['revision'] != previous['revision'],
        }
