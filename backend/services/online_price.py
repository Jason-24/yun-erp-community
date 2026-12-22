"""Validate the platform acknowledgement separately from the HTTP status."""
from decimal import Decimal, InvalidOperation

from services.ozon_api import OzonAPIError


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
