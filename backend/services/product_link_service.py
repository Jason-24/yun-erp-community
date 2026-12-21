"""Resolve a successfully published collection product to its public Ozon SKU."""
from models.product import Product, PublishTask
from models.account import Store
from services.ozon_api import get_product_info_list, OzonAPIError
from utils.security import decrypt_secret


class ProductLinkError(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def _positive_id(value):
    text = str(value or '').strip()
    return text if text.isascii() and text.isdigit() and int(text) > 0 else None


def _store_reference(product):
    """Collection records can use local IDs; publish tasks use Ozon seller IDs."""
    if product.get('storeId'):
        return product['storeId'], False
    if product.get('publishTaskId'):
        task = PublishTask.find_by_id(product['publishTaskId'])
        if task and task.get('productId') == product['id']:
            return task.get('storeId'), True
    return None, False


def _resolve_store(reference, from_task):
    if not reference:
        return None
    store_pk = _positive_id(reference)
    # Resolve in the source's namespace first, even if another shop's local ID
    # happens to equal this seller ID. Keep the other form for legacy records.
    if from_task:
        return Store.find_by_store_id(str(reference)) or (Store.find_by_id(int(store_pk)) if store_pk else None)
    return (Store.find_by_id(int(store_pk)) if store_pk else None) or Store.find_by_store_id(str(reference))


def marketplace_url(product_id):
    product = Product.find_by_id(product_id)
    if not product:
        raise ProductLinkError('商品不存在或已被删除。', 404)
    # status='published' is also set while import is still processing.
    state = product.get('publishStatus') or product.get('status')
    if state != 'published':
        raise ProductLinkError('商品尚未发布成功，请先在上架记录中确认发布结果。')
    platform_id = _positive_id(product.get('ozonProductId'))
    if not platform_id:
        raise ProductLinkError('尚未取得 Ozon 商品编号，请刷新上架记录中的发布状态后重试。')
    store_reference = _store_reference(product)
    store = _resolve_store(*store_reference)
    if not store or store.get('auth_status') != 'active':
        raise ProductLinkError('无法读取目标店铺，请先在店铺列表中检查该店铺的授权。')
    store_id = store['id']
    cached_sku = _positive_id(product.get('ozonMarketplaceSku'))
    if (cached_sku and str(product.get('ozonMarketplaceProductId')) == platform_id
            and str(product.get('ozonMarketplaceStoreId')) == str(store_id)):
        return f'https://www.ozon.ru/product/{cached_sku}/'
    client_id = store.get('client_id') or store.get('store_id')
    secret = decrypt_secret(store.get('api_key'))
    if not client_id or not secret:
        raise ProductLinkError('目标店铺缺少 API 授权信息，请完成授权后重试。')
    try:
        items = get_product_info_list([platform_id], client_id=str(client_id), api_key=secret)
    except OzonAPIError as error:
        if error.status_code == 429:
            raise ProductLinkError('Ozon 暂时限制了请求，请稍后手动重试。', 429) from None
        raise ProductLinkError('暂时无法从 Ozon 读取商品链接，请稍后手动重试。', 502) from None
    item = next((item for item in items if str(item.get('id') or item.get('product_id')) == platform_id), None)
    if not item:
        raise ProductLinkError('Ozon 暂未返回该商品的信息，发布成功后可能需要等待平台更新。')
    sku = _positive_id(item.get('sku'))
    if not sku:
        for source in item.get('sources') or []:
            if isinstance(source, dict):
                sku = _positive_id(source.get('sku'))
                if sku:
                    break
    if not sku:
        raise ProductLinkError('Ozon 尚未返回可访问的商品 SKU，可能仍在生成商品页，请稍后重试。')
    # Do not cache a response if another request republished this product meanwhile.
    current = Product.find_by_id(product_id)
    if not current:
        raise ProductLinkError('商品已被删除。', 404)
    if (str(current.get('ozonProductId')) != platform_id
            or str(current.get('storeId')) != str(product.get('storeId'))
            or _store_reference(current) != store_reference
            or current.get('publishTaskId') != product.get('publishTaskId')
            or (current.get('publishStatus') or current.get('status')) != 'published'):
        raise ProductLinkError('商品发布信息已更新，请刷新原商品列表后重试。')
    Product.update(product_id, {'ozonMarketplaceSku': sku,
        'ozonMarketplaceProductId': platform_id, 'ozonMarketplaceStoreId': store_id})
    return f'https://www.ozon.ru/product/{sku}/'
