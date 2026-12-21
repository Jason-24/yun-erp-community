# Modified by Yun-ERP maintainers. Rebuilt from the readable source at 3611402.
"""Yun-ERP publishing: payload."""
import os
import copy
from services.platform_sku_service import ensure_platform_sku_codes
from services.price_policy import apply_automatic_old_prices
from services.content_fields import annotation_text, rich_document
from . import _compat as service


def validate_ozon_product_items(product, items):
    """Validate assembled items against the target category's live schema."""
    errors = []
    warnings = []
    desc_cat_id = product.get('descriptionCategoryId')
    type_id = product.get('typeId')
    if not desc_cat_id or not type_id:
        return {
            'valid': False,
            'errors': ['缺少 descriptionCategoryId 或 typeId'],
            'warnings': [],
        }

    try:
        from services.ozon_api import get_category_attributes, validate_category_pair
        pair_result = validate_category_pair(desc_cat_id, type_id)
        if not pair_result.get('valid'):
            return {
                'valid': False,
                'errors': [f'类目 ID 对无效: {pair_result.get("reason", "未知原因")}'],
                'warnings': [],
                'category': pair_result,
            }
        result = get_category_attributes(desc_cat_id, type_id, language='RU')
        category_attrs = result.get('result', []) if result else []
    except Exception as exc:
        return {
            'valid': False,
            'errors': [f'无法加载 Ozon 类目属性定义: {exc}'],
            'warnings': [],
        }

    schema = {
        attr.get('id'): attr
        for attr in category_attrs
        if isinstance(attr, dict) and attr.get('id')
    }
    required_ids = {
        attr_id for attr_id, attr in schema.items()
        if attr.get('is_required') or attr.get('required')
    }

    for index, item in enumerate(items or [], start=1):
        prefix = f'item[{index}]'
        for field in ('name', 'offer_id', 'description_category_id', 'type_id', 'price'):
            if item.get(field) in (None, '', []):
                errors.append(f'{prefix} 缺少 {field}')
        if not item.get('images'):
            errors.append(f'{prefix} 缺少商品图片')
        for field, field_label in (
            ('weight', '重量(weight)'),
            ('width', '宽度(width)'),
            ('height', '高度(height)'),
            ('depth', '深度(depth)'),
        ):
            try:
                if float(item.get(field) or 0) <= 0:
                    errors.append(
                        f'{prefix} {field_label} 必须大于 0'
                        '（请在商品编辑页填写该 SKU 的长/宽/高或重量，单位 mm/g）'
                    )
            except (TypeError, ValueError):
                errors.append(f'{prefix} {field_label} 格式无效')

        # 密度体检：Ozon 用重量/体积判断 "Неверные габариты или вес"，
        # 报 [density] 警告时商品虽然创建成功，但会被限流/不给流量。
        try:
            volume_l = (
                float(item.get('width') or 0)
                * float(item.get('height') or 0)
                * float(item.get('depth') or 0)
            ) / 1_000_000.0
            weight_g = float(item.get('weight') or 0)
            if volume_l > 0 and weight_g > 0:
                density = weight_g / volume_l
                if density < 20 or density > 600:
                    warnings.append(
                        f'{prefix} 重量/尺寸比例异常（密度 {density:.1f} g/L）：'
                        f'{weight_g:g}g ÷ '
                        f'{item.get("width")}×{item.get("height")}×{item.get("depth")}mm，'
                        'Ozon 会报 [density] 警告，请核对重量（克）与长/宽/高（毫米）'
                    )
        except (TypeError, ValueError):
            pass

        # 划线价体检：Ozon 会报
        # "[price] Зачёркнутая цена должна быть выше предельной цены"
        def check_old_price(container, container_prefix):
            raw_old_price = container.get('old_price')
            if raw_old_price in (None, ''):
                return
            try:
                old_value = float(raw_old_price)
                price_value = float(container.get('price') or 0)
            except (TypeError, ValueError):
                return
            if not price_value or not old_value:
                return
            if old_value <= price_value:
                warnings.append(
                    f'{container_prefix} 划线价({old_value:g})不高于售价({price_value:g})，'
                    'Ozon 会丢掉划线价，请把划线价调到售价之上'
                )

        check_old_price(item, prefix)

        attrs = item.get('attributes') if isinstance(item.get('attributes'), list) else []
        attr_ids = []
        for attr in attrs:
            if not isinstance(attr, dict) or not attr.get('id'):
                continue
            attr_id = attr['id']
            attr_ids.append(attr_id)
            attr_schema = schema.get(attr_id)
            if not attr_schema:
                warnings.append(f'{prefix} 属性 {attr_id} 不属于当前类目，已忽略风险')
                continue
            values = attr.get('values') if isinstance(attr.get('values'), list) else []
            if attr_schema.get('dictionary_id'):
                invalid = [value for value in values if not value.get('dictionary_value_id')]
                if invalid:
                    invalid_texts = [
                        str(value.get('value') or '').strip()
                        for value in invalid
                        if str(value.get('value') or '').strip()
                    ]
                    detail = f': {", ".join(invalid_texts[:3])}' if invalid_texts else ''
                    errors.append(
                        f'{prefix} 字典属性 {attr_schema.get("name") or attr_id} '
                        f'缺少 dictionary_value_id{detail}'
                    )
            max_count = int(attr_schema.get('max_value_count') or 0)
            if max_count and len(values) > max_count:
                errors.append(f'{prefix} 属性 {attr_schema.get("name") or attr_id} 最多允许 {max_count} 个值')

        duplicate_ids = sorted({attr_id for attr_id in attr_ids if attr_ids.count(attr_id) > 1})
        if duplicate_ids:
            errors.append(f'{prefix} 存在重复属性 ID: {duplicate_ids}')
        missing_required = sorted(required_ids - set(attr_ids))
        for attr_id in missing_required:
            errors.append(f'{prefix} 缺少必填属性: {schema[attr_id].get("name") or attr_id} ({attr_id})')

        # 简介（Аннотация）体检：Ozon 审核阶段才会报的错误，提前在本地拦下。
        # 真实错误示例：DESCRIPTION_DECLINE「Описание товара полностью на латинице」
        # （采集来的富文本里只有占位文字 "test"，全是拉丁字母 → 直接拒审）
        annotation_sources = []
        raw_description = item.get('description')
        if isinstance(raw_description, str) and raw_description.strip():
            annotation_sources.append(raw_description)
        for attr in attrs:
            if not isinstance(attr, dict) or str(attr.get('id')) not in (
                str(service.ANNOTATION_ATTRIBUTE_ID), str(service.RICH_CONTENT_ATTRIBUTE_ID)
            ):
                continue
            for value in attr.get('values') or []:
                if isinstance(value, dict) and value.get('value'):
                    annotation_sources.append(value['value'])
        checked_annotations = set()
        for raw_annotation in annotation_sources:
            visible = service._rich_content_visible_text(raw_annotation)
            if visible in checked_annotations:
                continue
            checked_annotations.add(visible)
            for problem in service.describe_annotation_problems(visible):
                warnings.append(f'{prefix} {problem}')

        for source_index, source in enumerate(item.get('sources') or [], start=1):
            source_prefix = f'{prefix}.sources[{source_index}]'
            if not source.get('offer_id'):
                errors.append(f'{source_prefix} 缺少 offer_id')
            if source.get('price') in (None, ''):
                errors.append(f'{source_prefix} 缺少 price')
            check_old_price(source, source_prefix)
            source_attr_ids = []
            for attr in source.get('attributes') or []:
                if not isinstance(attr, dict) or not attr.get('id'):
                    continue
                attr_id = attr['id']
                source_attr_ids.append(attr_id)
                attr_schema = schema.get(attr_id)
                if not attr_schema:
                    warnings.append(f'{source_prefix} 属性 {attr_id} 不属于当前类目')
                    continue
                values = attr.get('values') if isinstance(attr.get('values'), list) else []
                if attr_schema.get('dictionary_id') and any(
                    not value.get('dictionary_value_id') for value in values
                ):
                    errors.append(
                        f'{source_prefix} 字典属性 {attr_schema.get("name") or attr_id} 缺少 dictionary_value_id'
                    )
            duplicate_source_ids = sorted({
                attr_id for attr_id in source_attr_ids if source_attr_ids.count(attr_id) > 1
            })
            if duplicate_source_ids:
                errors.append(f'{source_prefix} 存在重复属性 ID: {duplicate_source_ids}')

    return {
        'valid': not errors,
        'errors': list(dict.fromkeys(errors)),
        'warnings': list(dict.fromkeys(warnings)),
    }

def _get_store_currency(store_id=None):
    """获取店铺合同币种（权威来源，Ozon 不允许跨币种发布）

    跨境店铺通常使用 CNY（人民币），本地俄罗斯店铺使用 RUB。

    Args:
        store_id: 平台店铺 ID，或在线商品记录关联的本地主键。

    Returns: 币种代码字符串（如 'CNY'/'RUB'），无可用店铺时返回 None
    """
    try:
        from models.account import Store
        if store_id:
            store = Store.find_by_store_id(store_id)
            if not store:
                store = Store.find_by_id(store_id)
            if store:
                return store.get('currency') or None
            return None
        # 未指定店铺时用第一个已授权店铺的合同币种，避免落到 .env 里的
        # OZON_CURRENCY_CODE（可能与店铺实际合同币种不一致，导致 400）
        for candidate in Store.find_all() or []:
            status = str(candidate.get('auth_status') or 'active').lower()
            if status == 'active' and candidate.get('currency'):
                return candidate.get('currency')
    except Exception as e:
        print(f'[币种] 查询店铺币种失败: {e}')
    return None

def _first_positive_number(*values):
    for value in values:
        if value in (None, '', []):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number > 0:
            return number
    return 0

def _normalize_dimension_mm(value, sku_hint=0):
    number = _first_positive_number(value)
    hint = _first_positive_number(sku_hint)
    if not number:
        return 0

    # If SKU has a plausible value and the product-level value is an exact
    # unit-conversion multiple, trust the SKU value. This catches 330 -> 33000
    # and 330 -> 330000 without changing correctly entered dimensions.
    if hint:
        for factor in (10, 100, 1000):
            if abs(number - hint * factor) < 0.01:
                return hint

    # Ozon expects millimeters. Values above a few meters are almost always a
    # duplicated conversion from cm/m to mm in this workflow.
    while number > 3000:
        number = number / 10
    return number

def _resolve_item_weight(product):
    """item 级重量（克）：商品重量与各 SKU 重量取最大值

    商品级 weight 经常是 1 这种占位值，而 SKU 里填的是 500。
    只取商品级重量会让 Ozon 算出的密度离谱，发布后报：
        [density] Неверные габариты или вес: исправьте их и снова загрузите товар
    """
    weights = [_first_positive_number(product.get('weight'))]
    for sku in product.get('skus') or []:
        if isinstance(sku, dict):
            weights.append(_first_positive_number(sku.get('weight')))
    positive = [weight for weight in weights if weight]
    return max(positive) if positive else 0

def _resolve_item_dimensions(product):
    dimensions = product.get('dimensions') if isinstance(product.get('dimensions'), dict) else {}
    skus = product.get('skus') or []
    first_sku = next((sku for sku in skus if isinstance(sku, dict)), None)
    sku_length = _first_positive_number(first_sku.get('length'), first_sku.get('depth')) if first_sku else 0
    sku_width = _first_positive_number(first_sku.get('width')) if first_sku else 0
    sku_height = _first_positive_number(first_sku.get('height')) if first_sku else 0

    length = _normalize_dimension_mm(
        _first_positive_number(product.get('length'), dimensions.get('length'), dimensions.get('depth')),
        sku_length,
    )
    width = _normalize_dimension_mm(
        _first_positive_number(product.get('width'), dimensions.get('width')),
        sku_width,
    )
    height = _normalize_dimension_mm(
        _first_positive_number(product.get('height'), dimensions.get('height')),
        sku_height,
    )

    if first_sku and (not length or not width or not height) and sku_length and sku_width and sku_height:
        return sku_length, sku_width, sku_height

    return length, width, height

# "型号名称"类目属性的关键词（中/俄/英），用于将 mergeCode 注入对应属性
_MODEL_ATTR_KEYWORDS = ('型号', 'Название модели', 'Артикул производителя', '厂商型号', 'model_name', 'Model Name')

def _inject_merge_code_to_model_attr(attrs, merge_code):
    """将"合并编号"(mergeCode) 注入到"型号名称"类目属性中

    匹配规则：属性名/中文名包含型号相关关键词（型号/Название модели/Артикул производителя 等）
    注入策略：
    - mergeCode 是 DOM 生成货号，对合并卡片型号属性具有最高优先级
    - 只保留一个"型号名称（针对合并为一张商品卡片）"属性
    - 若未找到精确合并属性，才回退到第一个通用型号属性

    Args:
        attrs: 商品属性列表 [{ id, name?, value?, ... }]
        merge_code: 合并编号字符串

    Returns:
        list: 处理后的属性列表（原列表的浅拷贝）
    """
    if not merge_code or not isinstance(attrs, list):
        return attrs

    exact_indexes = []
    fallback_indexes = []
    for index, attr in enumerate(attrs):
        if not isinstance(attr, dict):
            continue
        attr_name = (str(attr.get('name', '')) + ' ' + str(attr.get('name_zh', ''))).lower()
        if any(marker in attr_name for marker in ('для объединения в одну карточку', '针对合并为一张商品卡片')):
            exact_indexes.append(index)
        elif any(keyword.lower() in attr_name for keyword in _MODEL_ATTR_KEYWORDS):
            fallback_indexes.append(index)

    candidates = exact_indexes or fallback_indexes[:1]
    if not candidates:
        return attrs

    target_index = candidates[0]
    target_attr = attrs[target_index]
    target_id = target_attr.get('id')
    result = []
    for index, attr in enumerate(attrs):
        if index == target_index:
            normalized = dict(attr)
            normalized['value'] = str(merge_code)
            normalized['values'] = [{'value': str(merge_code)}]
            normalized.pop('dictionary_value_id', None)
            normalized.pop('dictionary_value_ids', None)
            result.append(normalized)
            continue
        if index in candidates or (target_id and isinstance(attr, dict) and attr.get('id') == target_id):
            continue
        result.append(attr)
    return result

def _inject_product_video_attributes(attrs, product):
    """Rebuild Ozon video attributes from ERP's canonical video fields."""
    attrs = [dict(attr) for attr in attrs if isinstance(attr, dict)] if isinstance(attrs, list) else []
    video_attr_ids = {'21845', '21841', '21837', '22273'}
    attrs = [attr for attr in attrs if str(attr.get('id') or '') not in video_attr_ids]

    def video_url(value):
        if isinstance(value, dict):
            value = value.get('url') or value.get('src') or value.get('video_url') or value.get('videoUrl')
        value = str(value or '').strip()
        return value if value.startswith(('http://', 'https://', '/api/')) else ''

    flat_videos = list(dict.fromkeys(
        value for value in (video_url(item) for item in (product.get('videos') or [])) if value
    ))
    cover = video_url(product.get('coverVideoUrl')) or (flat_videos[0] if flat_videos else '')
    description_videos = [video_url(item) for item in (product.get('videoList') or [])]
    if not description_videos:
        description_videos = [value for value in flat_videos if value != cover]
    description_videos = list(dict.fromkeys(
        value for value in description_videos if value and value != cover
    ))[:5]

    if cover:
        attrs.append({'id': 21845, 'values': [{'value': cover}]})
    if description_videos:
        attrs.append({
            'id': 21841,
            'values': [{'value': value} for value in description_videos],
        })
    return attrs

def build_ozon_product_item(product, store_id=None):
    """将本地商品数据组装为 Ozon /v3/product/import 要求的 item 格式

    分层处理：
    - 顶层固定字段：name, offer_id, price, weight, dimensions 等
    - 动态类目属性：attributes 数组（内容因类目而异）
    - SKU多规格数据：sources 数组（多规格商品）

    Args:
        product: 本地商品对象
        store_id: 目标店铺 ID（用于确定币种）。
    """
    apply_automatic_old_prices(product)
    service._normalize_product_category_ids(product)
    ensure_platform_sku_codes(product)
    images = product.get('images') or []
    primary_image = images[0] if images else ''
    depth, width, height = _resolve_item_dimensions(product)
    weight_grams = _resolve_item_weight(product)

    # 产品级 offer_id（货号）：使用第一个 SKU 的平台SKU（skuCode）
    # 与 Ozon 创建商品页"货号"字段对应；回退到商品 ID
    skus = product.get('skus') or []
    first_sku_code = ''
    if skus and isinstance(skus, list) and skus[0]:
        first_sku_code = skus[0].get('skuCode') or skus[0].get('offerId') or ''

    # 将"合并编号"(mergeCode) 注入"型号名称"类目属性
    # 与 Ozon 创建商品页"型号名称"(Название модели) 字段对应
    # 在 build_ozon_attributes 之前处理，确保空值的型号属性被填充
    product_attrs = product.get('attributes', [])
    if isinstance(product_attrs, list):
        product_attrs = _inject_merge_code_to_model_attr(product_attrs, product.get('mergeCode', ''))
        product_attrs = _inject_product_video_attributes(product_attrs, product)

    # 基础 item（产品级）
    # currency_code: 必须与店铺合同币种一致（Ozon 不允许跨币种发布）
    # 优先级：店铺合同币种（权威） > 环境变量 OZON_CURRENCY_CODE > 默认 CNY
    # 注意：不使用商品的 currencyCode 字段，因为它可能被错误设置（如 RUB）导致发布失败
    currency_code = service._get_store_currency(store_id) or os.environ.get('OZON_CURRENCY_CODE', 'CNY')
    item = {
        'name': product.get('title', ''),
        'offer_id': first_sku_code or str(product.get('id', '')),
        'description_category_id': product.get('descriptionCategoryId'),
        'type_id': product.get('typeId'),
        'price': str(product.get('price', '') or ''),
        'currency_code': currency_code,
        'vat': service.VAT_MAP.get(str(product.get('vatRate', '')), '0'),
        'weight': weight_grams,
        'weight_unit': 'g',
        'dimension_unit': 'mm',
        'width': width,
        'height': height,
        'depth': depth,
        'primary_image': primary_image,
        'images': images,
        'attributes': service.build_ozon_attributes(product_attrs),
    }

    # 可选字段：仅在有值时添加
    old_price = product.get('oldPrice') or ''
    if old_price:
        item['old_price'] = str(old_price)

    # 商品描述（纯文本）
    description = product.get('description') or ''
    if description:
        item['description'] = description
    # Existing drafts may only have Rich Content at product level.
    rich_source = product.get('richContent') or (description if rich_document(description) else '')
    if rich_source and not any(str(attr.get('id')) == '11254' for attr in item['attributes']):
        item['attributes'].append({'id': 11254, 'values': [{'value': rich_source}]})
    if product.get('plainDescription'):
        item['description'] = annotation_text(product['plainDescription'])

    barcode = product.get('barcode') or ''
    if barcode:
        item['barcode'] = barcode

    brand = product.get('brand') or '无品牌'
    item['vendor'] = brand

    # 视频URL列表
    videos = product.get('videos') or []
    if videos:
        item['videos'] = videos

    # 评价积分
    points_for_reviews = product.get('pointsForReviews') or ''
    if points_for_reviews:
        item['points_for_reviews'] = points_for_reviews

    # SKU多规格数据（sources）
    skus = product.get('skus') or []
    sku_attrs = product.get('skuAttrs') or []
    if skus:
        item['sources'] = service.build_ozon_skus(skus, sku_attrs, product)

    service.normalize_rich_content_attribute_values([item])
    return item

def _sku_offer_id(sku):
    if not isinstance(sku, dict):
        return ''
    return str(
        sku.get('offerId')
        or sku.get('skuCode')
        or sku.get('offer_id')
        or sku.get('title')
        or ''
    ).strip()

def _valid_skus(product):
    skus = product.get('skus') or product.get('skuList') or product.get('variants') or []
    if not isinstance(skus, list):
        return []
    return [sku for sku in skus if isinstance(sku, dict) and (_sku_offer_id(sku) or sku.get('price'))]

def _normalize_publish_mode(mode):
    mode = str(mode or '').strip().lower()
    if mode in ('split', 'separate', 'single', 'sku', 'sku_items', 'separate_skus'):
        return 'split'
    if mode in ('merge', 'variant', 'variants', 'group', 'grouped'):
        return 'merge'
    return ''

def _has_merge_model_id(product):
    # model_id comes from the extension "merge variants" field. mergeCode is not used
    # here because it may be auto-filled with the first offer_id for Ozon model attributes.
    for key in ('model_id', 'modelId', 'mergeModelId', 'merge_model_id'):
        value = product.get(key)
        if value is not None and str(value).strip():
            return True
    return False

def _should_split_sku_items(product, publish_mode=None):
    mode = _normalize_publish_mode(publish_mode or product.get('publishMode') or product.get('publish_mode'))
    if mode == 'split':
        return True
    if mode == 'merge':
        return False
    return len(_valid_skus(product)) > 1 and not _has_merge_model_id(product)

def _product_for_single_sku(product, sku):
    split_product = copy.deepcopy(product)
    split_sku = copy.deepcopy(sku)
    offer_id = _sku_offer_id(sku)
    if offer_id:
        split_sku.setdefault('skuCode', offer_id)
        split_sku.setdefault('offerId', offer_id)
    base_title = str(product.get('title') or '').strip()

    split_product['skus'] = [split_sku]
    split_product['skuList'] = [copy.deepcopy(split_sku)]
    split_product['variants'] = [copy.deepcopy(split_sku)]
    split_product['offerId'] = offer_id
    # 商品级 mergeCode 是型号名称，不能被 SKU 的 offer_id 覆盖。
    split_product['mergeCode'] = product.get('mergeCode') or offer_id or ''
    # SKU dimensions such as color, size and quantity belong exclusively in
    # Ozon attributes. Appending combo values here polluted the product name.
    split_product['title'] = base_title or str(sku.get('title') or '').strip()

    for sku_key, product_key in (
        ('price', 'price'),
        ('oldPrice', 'oldPrice'),
        ('barcode', 'barcode'),
        ('weight', 'weight'),
        ('length', 'length'),
        ('width', 'width'),
        ('height', 'height'),
    ):
        value = sku.get(sku_key)
        if value not in (None, '', []):
            split_product[product_key] = value

    split_product['images'] = _sku_publish_gallery(product, sku)

    return split_product

def _sku_publish_gallery(product, sku):
    if sku.get('imagesCleared'):
        return []
    images = sku.get('images') or []
    if not sku.get('imagesAuthoritative') and not images:
        # A saved SKU gallery is complete, including older editor saves without
        # the authoritative flag. Only a SKU with no gallery inherits shared images.
        images = images + (product.get('images') or [])
    return list(dict.fromkeys(image for image in images if image))

def _merge_source_attrs_to_item(item):
    sources = item.get('sources') or []
    if not sources or not isinstance(sources[0], dict):
        return item

    source_attrs = sources[0].get('attributes') or []
    if not isinstance(source_attrs, list) or not source_attrs:
        return item

    item_attrs = item.get('attributes') if isinstance(item.get('attributes'), list) else []
    by_id = {attr.get('id'): idx for idx, attr in enumerate(item_attrs) if isinstance(attr, dict) and attr.get('id')}

    for attr in source_attrs:
        if not isinstance(attr, dict) or not attr.get('id') or not attr.get('values'):
            continue
        if attr['id'] in by_id:
            item_attrs[by_id[attr['id']]] = attr
        else:
            by_id[attr['id']] = len(item_attrs)
            item_attrs.append(attr)

    item['attributes'] = item_attrs
    return item

def build_ozon_product_items(product, store_id=None, publish_mode=None):
    """Build one or many Ozon import items from one ERP product.

    merge mode: one Ozon card with multiple sources.
    split mode: one Ozon card per SKU, each card keeps a single source.
    """
    service._apply_authoritative_single_sku_images(product)
    service.normalize_collected_color_skus(product)
    ensure_platform_sku_codes(product)
    skus = _valid_skus(product)
    if not skus or not _should_split_sku_items(product, publish_mode):
        item = build_ozon_product_item(product, store_id=store_id)
        # Ozon item.attributes 是最终商品属性。单 SKU 及合并模式此前只把
        # 颜色名称等 SKU 属性放在 sources 中，导致后台看不到 10097。
        _merge_source_attrs_to_item(item)
        service.repair_dictionary_attribute_values([item], product)
        service.normalize_rich_content_attribute_values([item])
        return [item]

    items = []
    seen_offer_ids = set()
    for index, sku in enumerate(skus, start=1):
        split_product = _product_for_single_sku(product, sku)
        item = build_ozon_product_item(split_product, store_id=store_id)
        _merge_source_attrs_to_item(item)

        offer_id = str(item.get('offer_id') or '').strip()
        if not offer_id or offer_id in seen_offer_ids:
            offer_id = f'{product.get("id", "sku")}-{index}'
            item['offer_id'] = offer_id
            if item.get('sources'):
                item['sources'][0]['offer_id'] = offer_id
        seen_offer_ids.add(offer_id)
        items.append(item)

    service.repair_dictionary_attribute_values(items, product)
    service.normalize_rich_content_attribute_values(items)
    return items or [build_ozon_product_item(product, store_id=store_id)]
