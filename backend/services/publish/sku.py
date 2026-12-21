# Modified by Yun-ERP maintainers. Rebuilt from the readable source at 3611402.
"""Yun-ERP publishing: sku."""
import re
from services.ozon_api import OzonAPIError
from data.category_mapping_general import translate_color_to_ru as _translate_color_to_ru
from . import _compat as service


COLOR_NAME_KEYWORDS = ('颜色名称', 'Название цвета', 'название цвета', 'color name')

def _normalize_color_name_for_ozon(value):
    """Strip translated UI labels from Ozon 10097 text values."""
    text = str(value or '').strip()
    if not text:
        return ''
    text = text.replace('（', '(').replace('）', ')')
    has_cjk = bool(re.search(r'[\u3400-\u9fff]', text))
    if has_cjk:
        translated = [
            part.strip()
            for part in re.findall(r'\(([^()]*)\)', text)
            if part.strip()
            and not re.search(r'[\u3400-\u9fff]', part)
            and re.search(r'[A-Za-z\u0400-\u04ff]', part)
        ]
        if translated:
            text = ', '.join(translated)
        else:
            text = re.sub(r'[\u3400-\u9fff]+', ' ', text)
            text = re.sub(r'[()]', ' ', text)
    text = re.sub(r'\s+', ' ', text)
    text = re.sub(r'^\s*[,;/]+|[,;/]+\s*$', '', text)
    return text.strip()

def _normalize_dictionary_color_label(value):
    """Normalize scanner punctuation without changing the human color name."""
    text = re.sub(r'\s+', ' ', str(value or '')).strip()
    return re.sub(r'[.;。；]+$', '', text).strip()

def _split_dictionary_color_values(value):
    """Return individual values for Ozon multi-select color attribute 10096."""
    if isinstance(value, (list, tuple, set)):
        raw_values = value
    else:
        raw_values = re.split(r'[,，;；]+', str(value or ''))
    values = []
    for raw_value in raw_values:
        normalized = _normalize_dictionary_color_label(raw_value)
        if normalized and normalized not in values:
            values.append(normalized)
    return values

def _color_lookup_candidates(value):
    """颜色文本的候选匹配串（去掉采集序号/型号噪声，保留中文与颜色词）

    采集到的颜色值经常是 "1: 100 SU-57数码迷彩" 这种混合串：
    前面是扫描序号/来源 ID，后面才是真正的颜色名。直接拿整串去 Ozon
    颜色字典里查必然查不到，于是 payload 里落下一个纯文本值，
    被校验拦下报 "字典属性 Цвет товара 缺少 dictionary_value_id"。

    Returns:
        list[str]: 按优先级排列的候选串（原串、去噪串、中文片段、
                   括号内译名、中文→俄语译名）
    """
    text = _normalize_dictionary_color_label(value)
    if not text:
        return []

    candidates = [text]

    def _push(candidate):
        candidate = str(candidate or '').strip()
        if candidate and candidate not in candidates:
            candidates.append(candidate)

    # 去掉 "1: 100 " 这类采集序号前缀，以及紧跟的纯数字来源 ID
    stripped = re.sub(r'^\s*\d+\s*[:：]\s*', '', text)
    stripped = re.sub(r'^\s*\d+\s+', '', stripped).strip()
    _push(stripped)

    # 中文片段："SU-57数码迷彩" → "数码迷彩"
    for match in re.findall(r'[\u3400-\u9fff]+', text):
        _push(match)

    # 括号内的俄语/英语译名："白色（белый）" → "белый"
    for inner in re.findall(r'[（(]([^()（）]*)[）)]', text):
        _push(inner)

    # 俄语/英语单词（去掉数字与短噪声，保留 red/blue/чёрный 这类颜色词）
    for word in re.findall(r'[A-Za-z\u0400-\u04ff]+(?:-[A-Za-z\u0400-\u04ff]+)*', text):
        if len(word) >= 3:
            _push(word)

    # 中文→俄语映射（含模糊包含匹配）
    for candidate in list(candidates):
        try:
            _push(_translate_color_to_ru(candidate))
        except Exception:
            continue

    # 字典里没有该颜色时按近似取值链回退（如 迷彩 → камуфляж → хаки）
    for candidate in list(candidates):
        for alias in service._COLOR_DICTIONARY_ALIASES.get(candidate.strip().lower(), ()):
            _push(alias)

    return candidates

def promote_collected_sku_combos(product):
    """Build missing skuAttrs from scanner combo/attributes without inventing colors."""
    skus = product.get('skus') or []
    sku_attrs = product.get('skuAttrs') or []
    if not isinstance(skus, list) or not skus:
        return product
    if not isinstance(sku_attrs, list):
        sku_attrs = []

    values_by_key = {}
    repaired_explicit_color = False
    repaired_generic_names = set()
    explicit_color_keys = set()
    for sku in skus:
        if not isinstance(sku, dict):
            continue
        combo_source = sku.get('combo') if isinstance(sku.get('combo'), dict) else {}
        raw_attributes = sku.get('attributes') if isinstance(sku.get('attributes'), dict) else {}
        raw_color_key = next((key for key in raw_attributes if str(key).strip().lower() in {
            '\u0446\u0432\u0435\u0442', 'color', 'colour',
            '\u989c\u8272', '\u5546\u54c1\u989c\u8272',
        }), None)
        combo_items = list(combo_source.items())
        raw_color_value = raw_attributes.get(raw_color_key) if raw_color_key else None
        if (
            len(combo_items) == 1 and raw_color_key
            and str(combo_items[0][1] or '').strip() == str(raw_color_value or '').strip()
        ):
            # Historical normalization downgraded explicit Ozon Цвет aspects
            # to a generic variant. The source attributes are authoritative.
            source = {raw_color_key: raw_attributes.get(raw_color_key)}
            repaired_explicit_color = True
            repaired_generic_names.add(str(combo_items[0][0]))
            explicit_color_keys.add(str(raw_color_key).strip().lower())
        else:
            source = combo_source or raw_attributes
        source = source if isinstance(source, dict) else {}
        combo = dict(source)
        sku['combo'] = combo
        for key, value in combo.items():
            text = str(value or '').strip()
            if text and text not in values_by_key.setdefault(str(key), []):
                values_by_key[str(key)].append(text)

    color_pattern = re.compile(
        r'(?:^|\s)(черн|бел|сер|беж|красн|син|голуб|зелен|зелён|желт|жёлт|розов|фиолет|корич|оранж|black|white|grey|gray|beige|red|blue|green|yellow|pink|purple|brown|orange)',
        re.I,
    )
    promoted = []
    for key, values in values_by_key.items():
        lower = key.lower()
        known_definition = None
        if 'российский размер' in lower or '俄罗斯尺码' in lower or 'russian size' in lower:
            known_definition = {'name': '俄罗斯尺码（Российский размер）', 'attrId': 4295, 'dictionaryId': 835, 'skuType': 'select', 'attrCategory': 'sales'}
        elif 'количество пар в упаковке' in lower or '每个包装的对数' in lower or 'pairs' in lower and 'pack' in lower:
            known_definition = {'name': '每个包装的对数（Количество пар в упаковке）', 'attrId': 9662, 'dictionaryId': 124411713, 'skuType': 'select', 'attrCategory': 'sales'}
        elif 'размер производителя' in lower or ('制造商' in lower and '尺码' in lower) or 'manufacturer size' in lower:
            known_definition = {'name': '由制造商规定尺码（Размер производителя）', 'attrId': 9533, 'skuType': 'info', 'attrCategory': 'info'}
        elif any(token in lower for token in ('название цвета', '颜色名称', 'color name')):
            known_definition = {'name': '颜色名称（Название цвета）', 'attrId': 10097, 'skuType': 'text', 'attrCategory': 'info'}
        elif any(token in lower for token in ('цвет товара', '商品颜色', 'product color')):
            known_definition = {'name': '商品颜色（Цвет товара）', 'attrId': 10096, 'dictionaryId': 1494, 'skuType': 'color', 'attrCategory': 'sales'}

        if known_definition:
            for sku in skus:
                combo = sku.get('combo') or {}
                if key in combo and key != known_definition['name']:
                    combo[known_definition['name']] = combo.pop(key)
            known_definition.update({'values': values, 'required': False})
            promoted.append(known_definition)
            continue

        is_generic_color = lower in {'color', 'colour', 'цвет'}
        is_explicit_color = lower in explicit_color_keys
        color_ratio = sum(bool(color_pattern.search(value)) for value in values) / max(1, len(values))
        if is_generic_color and not is_explicit_color and color_ratio < 0.6:
            # Historical scanners labeled every unstructured variant as color.
            new_name = '变体'
            for sku in skus:
                combo = sku.get('combo') or {}
                if key in combo:
                    combo[new_name] = combo.pop(key)
            promoted.append({
                'name': new_name, 'values': values, 'skuType': 'text',
                'attrCategory': 'sales', 'required': False,
            })
        elif is_generic_color or is_explicit_color:
            color_key = '商品颜色（Цвет товара）'
            color_name_key = '颜色名称（Название цвета）'
            for sku in skus:
                combo = sku.get('combo') or {}
                if key in combo:
                    value = combo.pop(key)
                    combo[color_key] = value
                    combo[color_name_key] = value
            promoted.extend([{
                'name': color_key, 'attrId': 10096, 'dictionaryId': 1494,
                'values': values, 'skuType': 'color', 'attrCategory': 'sales', 'required': False,
            }, {
                'name': color_name_key, 'attrId': 10097, 'values': values,
                'skuType': 'text', 'attrCategory': 'info', 'required': False,
            }])
        else:
            promoted.append({
                'name': key, 'values': values, 'skuType': 'text',
                'attrCategory': 'sales', 'required': False,
            })

    if repaired_explicit_color:
        sku_attrs = [
            attr for attr in sku_attrs
            if not (
                isinstance(attr, dict) and not attr.get('attrId')
                and str(attr.get('name') or '') in repaired_generic_names
            )
        ]

    for definition in promoted:
        definition_id = str(definition.get('attrId') or '')
        existing = next((attr for attr in sku_attrs if isinstance(attr, dict) and (
            (definition_id and str(attr.get('attrId') or attr.get('id') or '') == definition_id)
            or attr.get('name') == definition.get('name')
        )), None)
        if existing:
            existing.update({key: value for key, value in definition.items() if key != 'values' or not existing.get('values')})
        else:
            sku_attrs.append(definition)
    if sku_attrs:
        product['skuAttrs'] = sku_attrs
    return product

def clean_legacy_flattened_sku_aspects(product):
    """Remove guessed aspect fields from legacy rows that only had generic color."""
    skus = product.get('skus') or []
    if not isinstance(skus, list) or not skus:
        return product

    has_generic_variant = any(
        isinstance(attr, dict) and attr.get('name') == '变体'
        for attr in (product.get('skuAttrs') or [])
    )
    legacy_sources = [sku.get('attributes') for sku in skus if isinstance(sku, dict)]
    is_flattened = has_generic_variant and legacy_sources and all(
        isinstance(source, dict) and set(source.keys()).issubset({'color', 'colour', 'цвет'})
        for source in legacy_sources
    )
    if not is_flattened:
        return product

    guessed_ids = {'4295', '10096', '9662', '9533', '10097'}
    guessed_names = {
        '俄罗斯尺码（Российский размер）', '商品颜色（Цвет товара）',
        '每个包装的对数（Количество пар в упаковке）',
        '由制造商规定尺码（Размер производителя）', '颜色名称（Название цвета）',
    }
    product['skuAttrs'] = [
        attr for attr in (product.get('skuAttrs') or [])
        if str(attr.get('attrId') or attr.get('id') or '') not in guessed_ids
    ]
    for sku in skus:
        combo = sku.get('combo') if isinstance(sku.get('combo'), dict) else {}
        for name in guessed_names:
            combo.pop(name, None)
    return product

def promote_product_color_to_skus(product, resolve_dictionary=True):
    """Move collected item-level Ozon color into canonical per-SKU fields."""
    skus = product.get('skus') or []
    attrs = product.get('attributes') or []
    sku_attrs = product.get('skuAttrs') or []
    if not isinstance(skus, list) or not skus or not isinstance(attrs, list):
        return product

    existing_color = next((
        item for item in sku_attrs
        if isinstance(item, dict)
        and str(item.get('attrId') or item.get('id') or '') == '10096'
        and any(str(value or '').strip() for value in (item.get('values') or []))
    ), None)
    if existing_color and all(isinstance(sku.get('combo'), dict) and sku.get('combo') for sku in skus if isinstance(sku, dict)):
        return normalize_collected_color_skus(product)

    def attr_id(attr):
        return str(attr.get('id') or attr.get('attrId') or attr.get('attribute_id') or '')

    def is_product_color(attr):
        name = str(attr.get('name') or '').lower()
        return attr_id(attr) == '10096' or any(key in name for key in ('商品颜色', 'цвет товара', 'product color'))

    def is_color_name(attr):
        name = str(attr.get('name') or '').lower()
        return attr_id(attr) == '10097' or any(key.lower() in name for key in COLOR_NAME_KEYWORDS)

    color_attr = next((attr for attr in attrs if isinstance(attr, dict) and is_product_color(attr)), None)
    if not color_attr:
        return product
    color_name_attr = next((attr for attr in attrs if isinstance(attr, dict) and is_color_name(attr)), None)

    raw_value = color_attr.get('sourceValue') or color_attr.get('value') or ''
    color_values = [part.strip() for part in re.split(r'[,，;]+', str(raw_value)) if part.strip()]
    raw_ids = color_attr.get('dictionary_value_ids') or color_attr.get('dictionary_value_id') or []
    color_ids = raw_ids if isinstance(raw_ids, list) else [raw_ids]
    color_ids = [value for value in color_ids if value]

    if not color_values and color_ids and resolve_dictionary:
        try:
            from services.ozon_api import get_attribute_values_full
            result = get_attribute_values_full(
                product.get('descriptionCategoryId'), product.get('typeId'), 10096, language='RU'
            )
            by_id = {
                str(item.get('id') or item.get('value_id')): str(item.get('value') or '').strip()
                for item in (result.get('result', []) if result else [])
            }
            color_values = [by_id.get(str(value_id), '') for value_id in color_ids]
            color_values = [value for value in color_values if value]
        except Exception as error:
            print(f'[颜色回填] 字典值反查失败: {error}')

    if not color_values:
        return product

    raw_name = (color_name_attr or {}).get('sourceValue') or (color_name_attr or {}).get('value') or ''
    color_names = [part.strip() for part in re.split(r'[,，;]+', str(raw_name)) if part.strip()] or list(color_values)
    color_key = '商品颜色（Цвет товара）'
    color_name_key = '颜色名称（Название цвета）'

    def upsert(definition):
        existing = next((item for item in sku_attrs if isinstance(item, dict) and str(item.get('attrId') or item.get('id') or '') == str(definition['attrId'])), None)
        if existing:
            for key, value in definition.items():
                if key == 'values' or not existing.get(key):
                    existing[key] = value
            return existing
        sku_attrs.append(definition)
        return definition

    color_definition = upsert({
        'name': color_key, 'attrId': 10096, 'dictionaryId': 1494,
        'skuType': 'color', 'attrCategory': 'sales', 'values': color_values,
        'valueIds': color_ids[:len(color_values)], 'required': False,
    })
    name_definition = upsert({
        'name': color_name_key, 'attrId': 10097, 'skuType': 'text',
        'attrCategory': 'info', 'values': color_names, 'required': False,
    })

    for index, sku in enumerate(skus):
        if not isinstance(sku, dict):
            continue
        combo = sku.get('combo') if isinstance(sku.get('combo'), dict) else {}
        sku['combo'] = combo
        color = color_values[index] if index < len(color_values) else color_values[0]
        color_name = color_names[index] if index < len(color_names) else color_names[0]
        combo.setdefault(color_definition['name'], color)
        combo.setdefault(name_definition['name'], color_name)

    product['skuAttrs'] = sku_attrs
    return normalize_collected_color_skus(product)

def normalize_collected_color_skus(product):
    """Flatten Ozon collection colors into one valid value per SKU."""
    sku_attrs = product.get('skuAttrs') or []
    skus = product.get('skus') or []
    color_attr = next((a for a in sku_attrs if str(_sku_attr_id(a) or '') == '10096'), None)
    color_name_attr = next((a for a in sku_attrs if str(_sku_attr_id(a) or '') == '10097'), None)
    if not color_attr or not isinstance(skus, list):
        return product

    color_key = color_attr.get('name') or '商品颜色（Цвет товара）'
    color_name_key = color_name_attr.get('name') if color_name_attr else ''
    source_values = color_attr.get('values') if isinstance(color_attr.get('values'), list) else []
    source_ids = color_attr.get('valueIds') if isinstance(color_attr.get('valueIds'), list) else []
    normalized_values = []
    normalized_ids = []
    normalized_names = []
    can_align_source_values = len(source_values) == len(skus)
    color_pattern = re.compile(
        r'(黑|白|灰|米|红|蓝|绿|黄|粉|紫|棕|橙|черн|бел|сер|беж|красн|син|голуб|зелен|зелён|желт|жёлт|розов|фиолет|сирен|корич|оранж|black|white|grey|gray|beige|red|blue|green|yellow|pink|purple|brown|orange)',
        re.I,
    )

    def dictionary_colors(value):
        parts = _split_dictionary_color_values(value)
        color_parts = [part for part in parts if color_pattern.search(part)]
        has_non_color_spec = any(not color_pattern.search(part) for part in parts)
        if has_non_color_spec and color_parts:
            return color_parts
        return color_parts or parts[:1]

    def clean_color_name(value):
        value = re.sub(r'^\s*\d+\s*(?:спиц(?:ы)?|骨)?\s*[-–—:]\s*', '', str(value or ''), flags=re.I)
        value = re.sub(r'\s*\([^)]*[A-ZА-Я]-?\d{3,}[^)]*\)\s*$', '', value, flags=re.I)
        return _normalize_color_name_for_ozon(value)

    source_id_by_color = {}
    for source_index, source_value in enumerate(source_values):
        source_colors = dictionary_colors(source_value)
        raw_source_ids = source_ids[source_index] if source_index < len(source_ids) else None
        source_id_list = raw_source_ids if isinstance(raw_source_ids, list) else [raw_source_ids]
        source_id_list = [item for item in source_id_list if item]
        for color_index, source_color in enumerate(source_colors):
            if color_index < len(source_id_list):
                source_id_by_color.setdefault(source_color.casefold(), source_id_list[color_index])
    colors_by_source_id = {}
    for source_color, source_id in source_id_by_color.items():
        colors_by_source_id.setdefault(str(source_id), set()).add(source_color)
    suspicious_source_ids = {
        source_id for source_id, colors in colors_by_source_id.items() if len(colors) > 1
    }

    for index, sku in enumerate(skus):
        if not isinstance(sku, dict):
            continue
        combo = sku.get('combo') if isinstance(sku.get('combo'), dict) else {}
        sku['combo'] = combo
        source_attributes = sku.get('attributes') if isinstance(sku.get('attributes'), dict) else {}
        source_keys = [str(key or '').strip().lower() for key in source_attributes]
        has_source_size = any(key in {'размер', 'size', '尺码', '尺寸'} for key in source_keys)
        has_source_color = any(key in {'цвет', 'color', 'colour', '颜色', '商品颜色'} for key in source_keys)
        if has_source_size and not has_source_color:
            # Older normalization copied the first product color into aspect rows
            # that were collected from a size-only Ozon dimension.
            combo.pop(color_key, None)
            if color_name_key:
                combo.pop(color_name_key, None)
        raw_color = combo.get(color_key)
        if not raw_color and (can_align_source_values or len(skus) == 1):
            raw_color = source_values[index] if index < len(source_values) else (source_values[0] if source_values else '')
        names = color_name_attr.get('values') if color_name_attr and isinstance(color_name_attr.get('values'), list) else []
        raw_name = combo.get(color_name_key) if color_name_key else ''
        if not raw_name and (len(names) == len(skus) or len(skus) == 1):
            raw_name = names[index] if index < len(names) else (names[0] if names else '')
        if raw_color and not color_pattern.search(str(raw_color)) and raw_name:
            raw_color = raw_name
        colors = dictionary_colors(raw_color)
        color_ids = []
        for color in colors:
            color_id = source_id_by_color.get(color.casefold())
            if not color_id or str(color_id) in suspicious_source_ids:
                resolved_color_id = service._find_color_id(
                    color,
                    description_category_id=product.get('descriptionCategoryId'),
                    type_id=product.get('typeId'),
                    attribute_id=_sku_attr_id(color_attr),
                    dictionary_id=_sku_attr_dictionary_id(color_attr),
                )
                color_id = resolved_color_id or color_id
            if color_id:
                color_ids.append(color_id)
        color_value = ', '.join(colors)
        if color_value:
            combo[color_key] = color_value
            if color_value not in normalized_values:
                normalized_values.append(color_value)
                normalized_ids.append(color_ids if len(color_ids) > 1 else (color_ids[0] if color_ids else None))
        if color_name_key:
            raw_name = raw_name or color_value
            color_name = clean_color_name(raw_name) or color_value
            if color_name and color_name not in normalized_names:
                combo[color_name_key] = color_name
                normalized_names.append(color_name)
        if product.get('title'):
            sku['title'] = product['title']

    if normalized_values:
        color_attr['values'] = normalized_values
        color_attr['valueIds'] = normalized_ids
    if color_name_attr is not None and normalized_names:
        color_name_attr['values'] = normalized_names
    return product

def _is_color_name_attr(attr):
    if not isinstance(attr, dict):
        return False
    if str(_sku_attr_id(attr) or '') == '10097':
        return True
    name = str(attr.get('name') or '').lower()
    return any(kw.lower() in name for kw in COLOR_NAME_KEYWORDS)

def _sku_attr_id(attr):
    if not isinstance(attr, dict):
        return None
    return attr.get('attrId') or attr.get('id') or attr.get('attribute_id') or attr.get('attributeId')

def _sku_attr_dictionary_id(attr):
    if not isinstance(attr, dict):
        return None
    return attr.get('dictionaryId') or attr.get('dictionary_id') or attr.get('dictionary')

def _match_sku_category_attr(attr, category_attrs):
    src_name = str(attr.get('name') or '')
    src_lower = src_name.lower()
    wants_color_name = _is_color_name_attr(attr)
    wants_color = (
        attr.get('skuType') == 'color'
        or src_lower in ('color', 'colour', 'цвет')
        or '颜色' in src_lower
        or 'цвет товара' in src_lower
    ) and not wants_color_name

    if wants_color_name:
        for cat_attr in category_attrs:
            if not isinstance(cat_attr, dict):
                continue
            name = (str(cat_attr.get('name') or '') + ' ' + str(cat_attr.get('name_zh') or '')).lower()
            if any(kw.lower() in name for kw in COLOR_NAME_KEYWORDS):
                return cat_attr

    if wants_color:
        for cat_attr in category_attrs:
            if not isinstance(cat_attr, dict):
                continue
            name = (str(cat_attr.get('name') or '') + ' ' + str(cat_attr.get('name_zh') or '')).lower()
            if (
                'цвет товара' in name
                or '商品颜色' in name
                or ('color' in name and not any(kw.lower() in name for kw in COLOR_NAME_KEYWORDS))
            ):
                return cat_attr

    for cat_attr in category_attrs:
        if isinstance(cat_attr, dict) and service._match_attr_name(src_name, cat_attr.get('name', ''), cat_attr.get('name_zh', '')):
            return cat_attr

    return None

def _resolve_sku_attr_defs(sku_attrs, product=None):
    if not isinstance(sku_attrs, list):
        return []

    resolved = [dict(attr) for attr in sku_attrs if isinstance(attr, dict)]
    missing_id_attrs = [a for a in resolved if a.get('name') and not _sku_attr_id(a)]
    if not missing_id_attrs or not product:
        return resolved

    desc_cat_id = product.get('descriptionCategoryId')
    type_id = product.get('typeId')
    if not desc_cat_id or not type_id:
        return resolved

    try:
        category_attrs = service._get_bilingual_category_attributes(desc_cat_id, type_id)
    except Exception as e:
        print(f'[build_ozon_skus] SKU属性ID匹配失败: {e}', flush=True)
        return resolved

    for attr in missing_id_attrs:
        matched_attr = _match_sku_category_attr(attr, category_attrs)
        if not matched_attr:
            continue

        attr['attrId'] = matched_attr.get('id')
        if matched_attr.get('dictionary_id'):
            attr['dictionaryId'] = matched_attr.get('dictionary_id')
        if _is_color_name_attr(attr):
            attr['skuType'] = attr.get('skuType') or 'text'
        elif attr.get('skuType') == 'color' or _sku_attr_dictionary_id(attr):
            attr['skuType'] = attr.get('skuType') or 'select'

    return resolved

def _ensure_color_name_in_sku_combos(skus, sku_attrs):
    """Backfill per-SKU color name values before publishing.

    The edit UI stores "Название цвета" as a SKU info attribute in skuAttrs.
    Older saved products, or products saved before the UI sync ran, may have the
    values in skuAttrs but not in each SKU combo. Ozon only receives SKU-level
    attributes from combo, so fill the missing combo key here as a final guard.
    """
    if not isinstance(skus, list) or not isinstance(sku_attrs, list):
        return

    color_attr = next((a for a in sku_attrs if isinstance(a, dict) and a.get('skuType') == 'color'), None)
    color_name_attr = next((a for a in sku_attrs if _is_color_name_attr(a)), None)
    if not color_name_attr:
        return

    color_name = color_attr.get('name') if color_attr else ''
    color_name_attr_name = color_name_attr.get('name')
    color_values = color_attr.get('values') if color_attr and isinstance(color_attr.get('values'), list) else []
    color_name_values = color_name_attr.get('values') if isinstance(color_name_attr.get('values'), list) else []
    if not color_name_attr_name or not color_name_values:
        return

    color_to_name = {}
    for idx, color_value in enumerate(color_values):
        if color_value and idx < len(color_name_values) and color_name_values[idx]:
            color_to_name[str(color_value)] = color_name_values[idx]

    for idx, sku in enumerate(skus):
        if not isinstance(sku, dict):
            continue
        combo = sku.setdefault('combo', {})
        if not isinstance(combo, dict):
            combo = {}
            sku['combo'] = combo
        if combo.get(color_name_attr_name):
            continue

        direct_value = (
            sku.get('colorName')
            or sku.get('color_name')
            or sku.get('Название цвета')
            or sku.get('颜色名称')
        )
        if direct_value:
            combo[color_name_attr_name] = direct_value
            continue

        color_value = combo.get(color_name) if color_name else None
        mapped_value = color_to_name.get(str(color_value)) if color_value is not None else None
        if not mapped_value and idx < len(color_name_values):
            mapped_value = color_name_values[idx]
        if mapped_value:
            combo[color_name_attr_name] = mapped_value

def build_ozon_skus(skus, sku_attrs, product=None):
    """将本地SKU数据转换为 Ozon API 要求的 sources 格式

    本地格式: [{ title, combo, price, oldPrice, stock, weight, length, width, height, skuCode }]
    扩展格式: [{ sku, offerId, price, oldPrice, weight, length, width, height, barcode, title, image, images }]
    Ozon格式: [{ offer_id, price, stock, old_price, weight, dimensions, attributes }]

    Args:
        skus: SKU 列表
        sku_attrs: SKU 属性定义列表
        product: 完整商品对象（用于获取 descriptionCategoryId/typeId 以拉取颜色字典值）
    """
    if not skus or not isinstance(skus, list):
        return []

    sku_attrs = _resolve_sku_attr_defs(sku_attrs, product)
    _ensure_color_name_in_sku_combos(skus, sku_attrs)

    ozon_skus = []
    for sku in skus:
        if not sku or not isinstance(sku, dict):
            continue

        # offer_id 兼容多种字段名：扩展发送 offerId，本地存储为 skuCode
        offer_id = sku.get('offerId') or sku.get('skuCode') or sku.get('offer_id') or sku.get('title') or ''
        source = {
            'offer_id': offer_id,
            'price': str(sku.get('price', 0) or 0),
            'stock': int(sku.get('stock', 0) or 0),
        }

        # 划线价
        old_price = sku.get('oldPrice')
        if old_price:
            source['old_price'] = str(old_price)

        # 条形码
        barcode = sku.get('barcode', '')
        if barcode:
            source['barcode'] = barcode

        # SKU级别重量
        weight = sku.get('weight')
        if weight and float(weight) > 0:
            source['weight'] = float(weight)
            source['weight_unit'] = 'g'

        # SKU级别尺寸
        length = service._normalize_dimension_mm(sku.get('length') or sku.get('depth') or 0)
        width = service._normalize_dimension_mm(sku.get('width') or 0)
        height = service._normalize_dimension_mm(sku.get('height') or 0)
        if length or width or height:
            source['dimension_unit'] = 'mm'
            if length:
                source['depth'] = float(length)
            if width:
                source['width'] = float(width)
            if height:
                source['height'] = float(height)

        # SKU属性（颜色、尺码等组合）
        combo = sku.get('combo') or {}
        if combo and sku_attrs:
            sku_attr_list = []
            # SKU 图片列表（用于颜色样本图上传）
            sku_images = sku.get('images') or []
            print(f'[build_ozon_skus] SKU combo: {combo}', flush=True)
            print(f'[build_ozon_skus] sku_attrs: {[(a.get("name"), _sku_attr_id(a), a.get("skuType")) for a in sku_attrs if isinstance(a, dict)]}', flush=True)
            for attr_name, attr_value in combo.items():
                if not attr_value:
                    continue
                # 查找属性定义
                attr_def = None
                for a in (sku_attrs if isinstance(sku_attrs, list) else []):
                    if a and a.get('name') == attr_name:
                        attr_def = a
                        break
                attr_id = _sku_attr_id(attr_def)
                dictionary_id = _sku_attr_dictionary_id(attr_def)
                if not attr_def or not attr_id:
                    print(f'[build_ozon_skus] 跳过属性 "{attr_name}": attr_def={attr_def is not None}, attrId={_sku_attr_id(attr_def) if attr_def else None}', flush=True)
                    continue

                is_product_color = str(attr_id) == '10096' or attr_def.get('skuType') == 'color'
                if is_product_color and (dictionary_id or str(attr_id) == '10096'):
                    # 10096 是多选字典属性。每种颜色必须单独回填，不能把整串文本
                    # 当作一个字典值查询或提交。
                    color_values = _split_dictionary_color_values(attr_value)
                    stored_ids = []
                    definition_values = attr_def.get('values') if isinstance(attr_def.get('values'), list) else []
                    definition_ids = attr_def.get('valueIds') if isinstance(attr_def.get('valueIds'), list) else []
                    try:
                        value_index = definition_values.index(attr_value)
                    except ValueError:
                        value_index = -1
                    if value_index >= 0 and value_index < len(definition_ids):
                        raw_stored_ids = definition_ids[value_index]
                        stored_ids = raw_stored_ids if isinstance(raw_stored_ids, list) else [raw_stored_ids]

                    assembled_values = []
                    unresolved_colors = []
                    for color_index, color_value in enumerate(color_values):
                        color_id = stored_ids[color_index] if color_index < len(stored_ids) else None
                        if not color_id:
                            color_id = service._find_color_id(
                                color_value,
                                description_category_id=(product or {}).get('descriptionCategoryId'),
                                type_id=(product or {}).get('typeId'),
                                attribute_id=attr_id,
                                dictionary_id=dictionary_id or 1494,
                            )
                        if color_id:
                            assembled_values.append({'dictionary_value_id': color_id})
                        else:
                            # 字典属性不接受纯文本：提交文本会让整单校验失败，
                            # 或者 Ozon 接单但颜色丢失。这里丢弃无效值并记录，
                            # 由 repair_dictionary_attribute_values() 再尝试补救。
                            unresolved_colors.append(str(color_value))
                    if unresolved_colors:
                        print(
                            f'[build_ozon_skus] 颜色未匹配到 Ozon 字典值: {unresolved_colors} '
                            f'(attr_id={attr_id}, dictionary_id={dictionary_id or 1494})',
                            flush=True,
                        )
                    color_attr_item = {
                        'id': attr_id,
                        'values': assembled_values,
                    }
                    # 颜色样本图：将 SKU 图片作为颜色样本上传到 Ozon
                    # Ozon API 中颜色属性的 images 字段用于上传颜色样本图，
                    # 买家在商品页颜色切换器中可看到这些图片（而非标准圆形色块）
                    if sku_images and assembled_values:
                        # Ozon 限制每个颜色样本最多 8 张图片，取前 8 张
                        color_attr_item['images'] = sku_images[:8]
                    # 值全部解析失败时不提交空 values（Ozon 会报 values 为空）
                    if assembled_values:
                        sku_attr_list.append(color_attr_item)
                elif attr_def.get('skuType') == 'select' and dictionary_id:
                    # 销售属性（有字典，如尺码/尺寸等）：需要查找 dictionary_value_id
                    # 复用 _find_color_id 的字典查找逻辑（该函数适用于任何字典属性）
                    dict_value_id = service._find_color_id(
                        attr_value,
                        description_category_id=(product or {}).get('descriptionCategoryId'),
                        type_id=(product or {}).get('typeId'),
                        attribute_id=attr_id,
                        dictionary_id=dictionary_id,
                    )
                    if dict_value_id:
                        sku_attr_list.append({
                            'id': attr_id,
                            'values': [{'dictionary_value_id': dict_value_id}],
                        })
                    else:
                        print(
                            f'[build_ozon_skus] 销售属性字典值未匹配: "{attr_value}" (attr_id={attr_id})',
                            flush=True,
                        )
                else:
                    # 文本属性（包括 SKU信息属性：件数/颜色名称/长度/重量等）
                    text_value = _normalize_color_name_for_ozon(attr_value) if str(attr_id) == '10097' else str(attr_value)
                    if not text_value:
                        continue
                    sku_attr_list.append({
                        'id': attr_id,
                        'values': [{'value': text_value}]
                    })

            if sku_attr_list:
                source_attrs = {}
                for attr in sku_attr_list:
                    target = source_attrs.setdefault(attr['id'], {'id': attr['id'], 'values': []})
                    existing = {
                        (value.get('dictionary_value_id'), str(value.get('value') or ''))
                        for value in target['values']
                    }
                    for value in attr.get('values', []):
                        signature = (value.get('dictionary_value_id'), str(value.get('value') or ''))
                        if signature not in existing:
                            target['values'].append(value)
                            existing.add(signature)
                    if attr.get('images'):
                        target['images'] = list(dict.fromkeys(
                            (target.get('images') or []) + attr['images']
                        ))[:8]
                source['attributes'] = list(source_attrs.values())

        ozon_skus.append(source)

    return ozon_skus

def _match_color_in_dictionary(candidates, cached_values):
    """在 Ozon 字典值缓存中按候选串查 dictionary_value_id

    匹配策略（逐层放宽）：精确 → 包含 → 词级包含。
    字典缓存同时含俄语名、中文名与 info 里的分段词。

    Args:
        candidates: _color_lookup_candidates() 产出的候选串
        cached_values: {字典值文本: dictionary_value_id}

    Returns:
        str | None: 命中的 dictionary_value_id
    """
    if not candidates or not cached_values:
        return None

    normalized = [
        (str(name).strip().lower(), did)
        for name, did in cached_values.items()
        if name and did
    ]
    if not normalized:
        return None

    probes = [str(candidate).strip().lower() for candidate in candidates]
    probes = [probe for probe in probes if probe]

    for probe in probes:
        for name, did in normalized:
            if name == probe:
                return did

    for probe in probes:
        if len(probe) < 2:
            continue
        for name, did in normalized:
            if probe in name or name in probe:
                return did

    for probe in probes:
        probe_words = {word for word in re.split(r'[\s\-/,]+', probe) if len(word) >= 3}
        if not probe_words:
            continue
        for name, did in normalized:
            name_words = {word for word in re.split(r'[\s\-/,]+', name) if len(word) >= 3}
            if probe_words <= name_words:
                return did

    return None

def _find_color_id(color_name, description_category_id=None, type_id=None,
                   attribute_id=None, dictionary_id=None):
    """查找颜色名称对应的 Ozon dictionary_value_id

    查找策略（按优先级）：
    1. 从内存缓存查找（基于 description_category_id + type_id + attribute_id）
    2. 从 Ozon API 拉取颜色字典值并缓存，再查找
    3. 通过中文→俄语颜色名映射进行模糊匹配

    Args:
        color_name: 颜色名称（中文或俄语，可能包含"白色（белый）"格式）
        description_category_id: Ozon 二级类目 ID
        type_id: Ozon 三级类型 ID
        attribute_id: 颜色属性 ID
        dictionary_id: 颜色属性的字典 ID

    Returns:
        str: dictionary_value_id，未找到返回 None
    """
    if not color_name or not description_category_id or not type_id or not attribute_id:
        return None

    candidates = _color_lookup_candidates(color_name)
    if not candidates:
        return None

    cache_key = (description_category_id, type_id, attribute_id)

    # 1. 检查缓存
    with service._color_cache_lock:
        cached_values = service._color_cache.get(cache_key)
    if cached_values:
        matched = _match_color_in_dictionary(candidates, cached_values)
        if matched:
            return matched

    # 2. 从 Ozon API 拉取颜色字典值
    try:
        result = service.get_attribute_values_full(
            description_category_id, type_id, attribute_id, language='RU'
        )
        values = result.get('result', []) if result else []

        if not values:
            return None

        # 构建缓存：color_name -> dictionary_value_id
        with service._color_cache_lock:
            cached_values = {}
            for v in values:
                vid = v.get('id')
                vname = v.get('value', '')
                vinfo = v.get('info', '')
                if vid and vname:
                    # 同时缓存中文名和俄语名
                    cached_values[vname] = str(vid)
                    if vinfo:
                        cached_values[vinfo] = str(vid)
                    # 从 info 中提取俄语名（info 格式通常是 "中文 俄语"）
                    parts = vinfo.split()
                    for part in parts:
                        if part and part not in cached_values:
                            cached_values[part] = str(vid)
            service._color_cache[cache_key] = cached_values

        # 3. 在拉取的字典值中查找（精确 → 包含 → 词级）
        matched = _match_color_in_dictionary(candidates, cached_values)
        if matched:
            return matched

    except OzonAPIError as e:
        print(f'[颜色字典] 拉取失败: {e.message}')
    except Exception as e:
        print(f'[颜色字典] 查找异常: {e}')

    return None
