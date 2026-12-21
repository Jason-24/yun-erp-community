"""Apply explicitly confirmed extension estimates to collection drafts."""
from decimal import Decimal, InvalidOperation, ROUND_CEILING
import json

from models.account import Store
from services.exchange_rate_service import check_revision
from services.platform_sku_service import ensure_platform_sku_codes


def validate_pricing_confirmation(value):
    if not isinstance(value, dict):
        raise ValueError('定价确认数据无效，请重新计算')
    result = {}
    for key, label in (('sellPriceRub', '售价'), ('oldPriceRub', '划线价'),
                       ('weightG', '包装重量'), ('lengthMm', '包装长度'),
                       ('widthMm', '包装宽度'), ('heightMm', '包装高度')):
        raw = value.get(key)
        try:
            number = Decimal(str(raw))
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError(f'{label}必须为有效数字')
        if isinstance(raw, bool) or not number.is_finite() or not 0 < number <= 1000000000:
            raise ValueError(f'{label}必须大于0且不超过1000000000')
        if key.endswith(('G', 'Mm')) and number != number.to_integral_value():
            raise ValueError(f'{label}请以 g / mm 填写正整数')
        result[key] = number
    if result['oldPriceRub'] <= result['sellPriceRub']:
        raise ValueError('划线价必须大于售价，请调整划线价倍数后重新计算')
    scope = value.get('scope')
    if scope not in ('all', 'sku'):
        raise ValueError('请选择保存范围')
    result['scope'] = scope
    result['skuKey'] = str(value.get('skuKey') or '').strip()
    if scope == 'sku' and not result['skuKey']:
        raise ValueError('请选择需要保存的 SKU')
    revision = value.get('exchangeRateRevision')
    if type(revision) is not int:
        raise ValueError('缺少计算汇率版本，请重新打开定价工具并计算')
    check_revision(revision)
    result['exchangeRateRevision'] = revision
    return result


def pricing_confirmation_updates(product, confirmation):
    """Return only price/package changes; keep edited content and procurement data."""
    exchange = check_revision(confirmation['exchangeRateRevision'])
    store_id, store_name = product.get('storeId'), product.get('store')
    currency = 'CNY'  # Same default as the collection editor for unassigned drafts.
    if store_id or store_name:
        store = next((item for item in Store.find_all()
                      if (store_id and str(store_id) in (str(item.get('id')), str(item.get('store_id'))))
                      or (store_name and str(store_name) in (str(item.get('alias')), str(item.get('store_id'))))), None)
        if not store:
            raise ValueError('商品绑定店铺已不可用，请先在采集箱重新选择店铺')
        currency = str(store.get('currency') or '').upper()
    if currency not in ('CNY', 'RUB'):
        raise ValueError('确认定价暂支持人民币或卢布店铺，请先核对商品店铺币种')
    divisor = Decimal(str(exchange['rate'])) if currency == 'CNY' else Decimal(1)
    money = lambda key: float((confirmation[key] / divisor).quantize(Decimal('.01'), rounding=ROUND_CEILING))
    fields = {'price': money('sellPriceRub'), 'oldPrice': money('oldPriceRub'),
              'weight': int(confirmation['weightG']), 'length': int(confirmation['lengthMm']),
              'width': int(confirmation['widthMm']), 'height': int(confirmation['heightMm'])}
    if fields['oldPrice'] <= fields['price']:
        fields['oldPrice'] = float(Decimal(str(fields['price'])) + Decimal('.01'))
    skus = json.loads(json.dumps(product.get('skus') or [], ensure_ascii=False))
    if not skus and confirmation['scope'] == 'all':
        # A single-SKU page can have no explicit variant array. Persist a row so
        # the editor cannot regenerate its sale price from procurement defaults.
        sku_product = {**product, 'skus': [{
            'sourceSku': str(product.get('sku') or product.get('sourceId') or ''),
            'title': product.get('title') or '', 'combo': {},
            'sourcePrice': product.get('sourcePrice') if product.get('sourcePrice') is not None else product.get('price'),
            'images': product.get('images') or [],
        }]}
        ensure_platform_sku_codes(sku_product)
        skus = sku_product['skus']
    keys = ('sourceSku', 'source_sku', 'sku', 'skuId', 'skuCode', 'offerId', 'id')
    targets = [sku for sku in skus if isinstance(sku, dict) and (confirmation['scope'] == 'all'
               or any(str(sku.get(key) or '') == confirmation['skuKey'] for key in keys))]
    if confirmation['scope'] == 'sku' and len(targets) != 1:
        raise ValueError('所选 SKU 已变化，请重新打开商品并计算')
    for sku in targets:
        sku.update(fields)
        # Legacy publish rows may still prefer these aliases over standard fields.
        for alias, key in (('custom_weight', 'weight'), ('custom_depth', 'length'),
                           ('custom_width', 'width'), ('custom_height', 'height')):
            if alias in sku:
                sku[alias] = fields[key]
    updates = {'pricingConfirmation': {
        'sellPriceRub': float(confirmation['sellPriceRub']), 'currency': currency,
        'exchangeRate': exchange['rate'], 'exchangeRateRevision': exchange['revision'],
        'scope': confirmation['scope'], 'skuKey': confirmation['skuKey'],
    }}
    if confirmation['scope'] == 'all' or (skus and targets and targets[0] is skus[0]):
        updates.update(fields)
        updates.update(weightValue=fields['weight'], weightUnit='g')
    if skus:
        updates.update(skus=skus, skuList=json.loads(json.dumps(skus)), variants=json.loads(json.dumps(skus)))
    updates.update(currency=currency, currencyCode=currency)
    return updates
