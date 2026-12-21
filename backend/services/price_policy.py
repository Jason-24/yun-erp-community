"""Shared publication policy: an automatic old price follows the final sale price."""
from decimal import Decimal, InvalidOperation, ROUND_CEILING

from services.pricing_service import _get_pricing_config


def automatic_old_price(price, ratio=1.2):
    try:
        value = Decimal(str(price))
        if not value.is_finite() or value <= 0:
            return 0
        try:
            multiplier = Decimal(str(ratio))
        except (InvalidOperation, TypeError, ValueError):
            multiplier = Decimal('1.2')
        if not multiplier.is_finite() or multiplier < Decimal('1.05'):
            multiplier = Decimal('1.2')
        return float((value * multiplier).quantize(Decimal('0.01'), rounding=ROUND_CEILING))
    except (InvalidOperation, TypeError, ValueError):
        return 0


def apply_automatic_old_prices(product):
    if product.get('oldPriceMode') == 'manual':
        return product
    ratio = _get_pricing_config().get('old_price_ratio') or 1.2
    product['oldPrice'] = automatic_old_price(product.get('price'), ratio)
    for sku in product.get('skus') or []:
        if isinstance(sku, dict):
            sku['oldPrice'] = automatic_old_price(sku.get('price'), ratio)
    return product
