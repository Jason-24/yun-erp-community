"""Validate the platform acknowledgement separately from the HTTP status."""
from decimal import Decimal, InvalidOperation

from services.ozon_api import OzonAPIError
from db import query


def price_limits(store_id):
    return query('SELECT * FROM price_limits WHERE store_id=?', (store_id,), one=True)


def check_limits(limits, price, currency, original=None):
    if not limits:
        return
    if currency != limits['currency']:
        raise ValueError('店铺币种已改变，请重新配置调价保护')
    target = Decimal(checked_price(price))
    if limits['minimum'] is not None and target < Decimal(limits['minimum']):
        raise ValueError(f"调价保护：最低售价为 {limits['minimum']} {currency}")
    if limits['max_drop'] is not None and original is not None:
        before = Decimal(checked_price(original))
        if (before - target) * 100 > before * Decimal(limits['max_drop']):
            raise ValueError(f"调价保护：相对线上售价 {before} 的降幅超过 {limits['max_drop']}%")


def verify_before_write(shop, payloads, client, secret, *, expected=None, creating=False):
    """Validate all SKUs before sending any write. Only a confirmed absent offer may be new."""
    from services.ozon_api import read_offer_price
    from services.merchant import price_guard

    limits = price_limits(shop['id'])
    payloads = list(payloads)
    guard_offer = price_guard(shop['id'], (p.get('offer_id') for p in payloads if p.get('price') is not None))
    if limits and limits['currency'] != shop['currency']:
        raise ValueError('店铺币种已改变，请重新配置调价保护')
    for payload in payloads:
        price = payload.get('price')
        if price is None:
            continue
        currency = payload.get('currency_code') or shop['currency']
        check_limits(limits, price, currency)
        guard_offer(payload.get('offer_id'), price, currency)
        if expected is None and (not limits or limits['max_drop'] is None):
            continue
        offer = payload.get('offer_id')
        if not offer:
            raise ValueError('调价保护：缺少货号')
        try:
            current = (read_offer_price(offer, client, secret, distinguish_missing=True)
                       if creating else read_offer_price(offer, client, secret))
        except OzonAPIError as exc:
            raise ValueError('调价保护：无法核对线上售价，未提交') from exc
        if creating and current is None:
            if query("""SELECT 1 FROM online_products WHERE store_id=? AND
                     (ozon_offer_id=? OR (coalesce(ozon_offer_id,'')='' AND sku=?)) LIMIT 1""",
                     (shop['id'], offer, offer), one=True):
                raise ValueError('调价保护：已有货号的线上原价不明确，请先同步')
            continue
        if (not isinstance(current, dict) or not current.get('price')
                or current.get('currency_code', currency) != currency):
            raise ValueError('调价保护：线上原价或币种不明确，请先同步')
        original = checked_price(current['price'])
        if expected is not None and original != checked_price(expected, True):
            raise ValueError('线上原价有变，请重新同步和预览')
        check_limits(limits, price, currency, original)


def checked_price(raw, allow_zero=False):
    try:
        value = Decimal(str(raw))
        if (value.is_finite() and 0 <= value <= Decimal('999999999.99')
                and (value or allow_zero) and value == value.quantize(Decimal('.01'))):
            return format(value, '.2f')
    except InvalidOperation:
        pass
    raise ValueError('售价须大于零，金额最多两位小数')


def confirm_price(response, desired, read):
    pending = ('pending', '调价结果待确认，请稍后单条同步核对，勿重复提交')
    rows = response.get('result') if isinstance(response, dict) else None
    if not isinstance(rows, list):
        return pending
    matching = [r for r in rows if isinstance(r, dict) and str(r.get('offer_id')) == desired['offer_id']]
    if len(matching) != 1:
        return pending
    receipt = matching[0]
    if receipt.get('errors') or receipt.get('updated') is False:
        details = receipt.get('errors') if isinstance(receipt.get('errors'), list) else []
        reason = '、'.join(str(e.get('message') or e.get('code') or '') for e in details if isinstance(e, dict))
        return 'failed', '平台拒绝调价 ' + reason[:300]
    if receipt.get('updated') is True:
        try:
            actual = read()
            if (isinstance(actual, dict) and actual.get('currency_code', desired['currency_code']) == desired['currency_code']
                    and all(checked_price(actual.get(k), True) == desired[k] for k in ('price', 'old_price') if k in desired)):
                return 'verified', '售价已回读确认'
        except (OzonAPIError, ValueError):
            pass
    return pending
