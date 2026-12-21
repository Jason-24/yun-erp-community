"""One persisted CNY→RUB rate for live business calculations. Snapshots keep their own rate."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from db import get_connection


def validate_rate(value):
    if isinstance(value, bool):
        raise ValueError('汇率必须为有效数字')
    try:
        rate=Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError('汇率必须为有效数字')
    if not rate.is_finite() or not Decimal('0') < rate <= Decimal('1000000') or rate.as_tuple().exponent < -6:
        raise ValueError('汇率必须大于 0、不超过 1000000，最多保留 6 位小数')
    return float(rate)


def get_settings(conn=None, required=True):
    owned=conn is None
    if owned:conn=get_connection()
    try:
        row=conn.execute('SELECT exchange_rate_cny_to_rub,exchange_rate_updated_at,exchange_rate_revision,updated_at FROM pricing_config WHERE id=1').fetchone()
        try:rate=validate_rate(row['exchange_rate_cny_to_rub']) if row else None
        except ValueError:rate=None
        if rate is None and required:
            raise ValueError('系统汇率不可用，请在“系统设置 → 汇率设置”中配置')
        return {'currencyFrom':'CNY','currencyTo':'RUB','rate':rate,'inverseRate':1/rate if rate else None,
                'updatedAt':(row['exchange_rate_updated_at'] or row['updated_at']) if row else None,
                'revision':row['exchange_rate_revision'] if row else 0,'source':'system'}
    finally:
        if owned:conn.close()


def update_rate(value, expected_revision=None):
    rate=validate_rate(value)
    if expected_revision is not None and (isinstance(expected_revision,bool) or not isinstance(expected_revision,int) or expected_revision<1):
        raise ValueError('配置版本无效，请刷新后重试')
    conn=get_connection()
    try:
        with conn:
            conn.execute('BEGIN IMMEDIATE')
            previous=get_settings(conn,required=False)
            if expected_revision is not None and previous['revision']!=expected_revision:
                raise ValueError('汇率已被更新，请刷新后核对再保存')
            if previous['rate']!=rate:
                stamp=datetime.now(timezone.utc).isoformat(timespec='microseconds')
                conn.execute("UPDATE pricing_config SET exchange_rate_cny_to_rub=?,exchange_rate_updated_at=?,exchange_rate_revision=exchange_rate_revision+1,updated_at=datetime('now') WHERE id=1",(rate,stamp))
        return get_settings(conn)
    finally:conn.close()


def check_revision(revision, settings=None):
    settings=settings or get_settings()
    if revision is not None and (type(revision) is not int or revision!=settings['revision']):
        raise ValueError('系统汇率已更新，请刷新汇率后重新计算')
    return settings
