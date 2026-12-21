# Modified by Yun-ERP maintainers. Rebuilt from the readable source at 3611402.
"""Yun-ERP publishing: attributes."""
from . import _compat as service


# 属性名同义词映射（中 → 俄/英），用于采集属性与 Ozon 类目属性的跨语言匹配
_ATTR_NAME_SYNONYMS = {
    '品牌': ['бренд', 'brand', 'производитель', 'торговая марка'],
    '材质': ['материал', 'material', 'состав'],
    '颜色': ['цвет', 'color'],
    '尺寸': ['размер', 'size'],
    '重量': ['вес', 'weight', 'масса'],
    '产地': ['страна', 'country', 'страна производства', 'происхождение'],
    '生产国': ['страна производства', 'country of origin', 'страна-производитель'],
    '型号': ['модель', 'model', 'артикул производителя'],
    '年份': ['год', 'year', 'год выпуска'],
    '季节': ['сезон', 'season'],
    '风格': ['стиль', 'style'],
    '图案': ['узор', 'pattern', 'рисунок'],
    '性别': ['пол', 'gender'],
    '包装数量': ['количество в упаковке', 'package quantity', 'комплектация'],
    '目的年龄': ['возраст', 'age', 'целевой возраст'],
    '目标受众': ['целевая аудитория', 'target audience'],
    '保修期': ['гарантия', 'warranty', 'гарантийный срок'],
    '电池容量': ['емкость батареи', 'battery capacity', 'аккумулятор'],
    '电池续航': ['время работы', 'battery life', 'автономность'],
    '充电接口': ['зарядка', 'charging', 'порт зарядки', 'разъем зарядки'],
    '防水等级': ['водонепроницаемость', 'waterproof', 'защита от воды'],
    '蓝牙版本': ['версия bluetooth', 'bluetooth version', 'bluetooth'],
    '连接方式': ['подключение', 'connection', 'способ подключения'],
    '功率': ['мощность', 'power', 'ватт'],
    '电压': ['напряжение', 'voltage'],
    '容量': ['объем', 'capacity', 'вместимость'],
    '形状': ['форма', 'shape'],
    '用途': ['назначение', 'usage', 'применение'],
    '适用场景': ['случай применения', 'occasion', 'сценарий применения'],
    '功能': ['функция', 'function', 'функции'],
    '配件': ['комплектация', 'accessories', 'в комплекте'],
    '保质期': ['срок годности', 'shelf life', 'срок хранения'],
    '存储条件': ['условия хранения', 'storage conditions'],
    '面料': ['ткань', 'fabric', 'материал верха'],
    '里料': ['подкладка', 'lining'],
    '袖长': ['длина рукава', 'sleeve length'],
    '裤长': ['длина брюк', 'pants length'],
    '领型': ['воротник', 'collar', 'тип воротника'],
    '厚度': ['толщина', 'thickness'],
    '直径': ['диаметр', 'diameter'],
    '长度': ['длина', 'length'],
    '宽度': ['ширина', 'width'],
    '高度': ['высота', 'height'],
    '深度': ['глубина', 'depth'],
    '频率': ['частота', 'frequency'],
    '分辨率': ['разрешение', 'resolution'],
    '屏幕尺寸': ['размер экрана', 'screen size', 'диагональ экрана'],
    '存储容量': ['объем памяти', 'storage', 'память'],
    '运行内存': ['оперативная память', 'ram', 'ram-память'],
    '处理器': ['процессор', 'processor', 'cpu'],
    '核心数': ['количество ядер', 'cores', 'ядра'],
}

# 常见属性值同义词（中 → 俄/英），用于字典值匹配
_ATTR_VALUE_SYNONYMS = [
    ['中国', 'китай', 'china'],
    ['俄罗斯', 'россия', 'russia'],
    ['美国', 'сша', 'usa'],
    ['日本', 'япония', 'japan'],
    ['韩国', 'корея', 'korea'],
    ['德国', 'германия', 'germany'],
    ['法国', 'франция', 'france'],
    ['英国', 'великобритания', 'uk'],
    ['意大利', 'италия', 'italy'],
    ['西班牙', 'испания', 'spain'],
    ['土耳其', 'турция', 'turkey'],
    ['印度', 'индия', 'india'],
    ['男', 'мужской', 'male'],
    ['女', 'женский', 'female'],
    ['中性', 'унисекс', 'unisex'],
    ['春', 'весна', 'spring'],
    ['夏', 'лето', 'summer'],
    ['秋', 'осень', 'autumn'],
    ['冬', 'зима', 'winter'],
    ['是', 'да', 'yes', 'true'],
    ['否', 'нет', 'no', 'false'],
]

def _match_attr_name(src_name, ozon_name, ozon_name_zh):
    """属性名跨语言匹配（中/俄/英同义词）

    Args:
        src_name: 采集的属性名（可能是中文/俄文/英文）
        ozon_name: Ozon 类目属性名（通常是俄文）
        ozon_name_zh: Ozon 类目属性中文名
    Returns:
        bool: 是否匹配
    """
    if not src_name:
        return False
    s = str(src_name).lower().strip()
    o = str(ozon_name or '').lower().strip()
    oz = str(ozon_name_zh or '').lower().strip()

    # 精确匹配
    if s == o or s == oz:
        return True
    # 包含匹配（双向）
    if (o and (s in o or o in s)) or (oz and (s in oz or oz in s)):
        return True
    # 同义词匹配：src 是中文键
    syns = _ATTR_NAME_SYNONYMS.get(s)
    if syns:
        if any(syn in o or syn in oz for syn in syns):
            return True
    # 同义词匹配：src 是俄文/英文，反查中文键
    for zh_key, zh_syns in _ATTR_NAME_SYNONYMS.items():
        if s in zh_syns:
            if zh_key in o or zh_key in oz:
                return True
            if any(syn in o or syn in oz for syn in zh_syns):
                return True
            break
    return False

def _match_dict_value(src_value, dict_values):
    """字典值跨语言匹配

    Args:
        src_value: 采集的属性值（中文/俄文/英文）
        dict_values: Ozon 字典值列表 [{ value_id, value, value_zh, value_ru, value_en }]
    Returns:
        dict: 匹配到的字典值 { value_id, value } 或 None
    """
    if not src_value or not dict_values:
        return None
    src = str(src_value).strip()
    src_lower = src.lower()

    # 1. 精确匹配
    for v in dict_values:
        if not isinstance(v, dict):
            continue
        if (v.get('value_zh') == src or
            (v.get('value') and str(v['value']).lower() == src_lower) or
            (v.get('value_ru') and v['value_ru'].lower() == src_lower) or
            (v.get('value_en') and v['value_en'].lower() == src_lower)):
            return {'value_id': v.get('id') or v.get('value_id'), 'value': v.get('value', '')}

    # 1.5 语义匹配：先把采集串去噪/翻译成俄语（含近似色），再做全串相等比对。
    # 例："1: 100 SU-57数码迷彩" → "数码迷彩" → камуфляж → хаки
    for candidate in service._color_lookup_candidates(src):
        candidate_lower = candidate.lower()
        for v in dict_values:
            if not isinstance(v, dict):
                continue
            for name in (v.get('value'), v.get('value_ru'), v.get('value_zh'), v.get('value_en')):
                if name and str(name).strip().lower() == candidate_lower:
                    return {'value_id': v.get('id') or v.get('value_id'), 'value': v.get('value', '')}

    # 2. 包含匹配（双向）
    for v in dict_values:
        if not isinstance(v, dict):
            continue
        vzh = str(v.get('value_zh') or '')
        vru = str(v.get('value') or '')
        if (vzh and (src in vzh or vzh in src)) or \
           (vru and (src_lower in vru.lower() or vru.lower() in src_lower)):
            return {'value_id': v.get('id') or v.get('value_id'), 'value': v.get('value', '')}

    # 3. 同义词匹配
    for syns in _ATTR_VALUE_SYNONYMS:
        if src_lower in [s.lower() for s in syns]:
            for v in dict_values:
                if not isinstance(v, dict):
                    continue
                vru = str(v.get('value') or '').lower()
                vzh = str(v.get('value_zh') or '').lower()
                if any(syn.lower() in vru or syn.lower() in vzh for syn in syns):
                    return {'value_id': v.get('id') or v.get('value_id'), 'value': v.get('value', '')}
            break

    return None

def _match_large_dictionary_values(description_category_id, type_id, attribute_id, source_values,
                                   dictionary_id=None):
    """Resolve exact values within this category; never crawl the entire brand list."""
    from services.ozon_api import search_attribute_values
    from models.category import AttributeDictionaryValue

    remaining = {str(value).strip().casefold(): str(value).strip()
                 for value in source_values if str(value).strip()}
    matches = []
    local_complete = bool(dictionary_id and AttributeDictionaryValue.has_values(
        dictionary_id, type_id, description_category_id))
    for key, text in remaining.items():
        if local_complete:
            values = AttributeDictionaryValue.search_options(
                dictionary_id, type_id, description_category_id, keyword=text, page_size=100)['items']
        elif len(text) >= 2:
            result = search_attribute_values(description_category_id, type_id, attribute_id,
                                             text, language='RU', limit=100)
            values = result.get('result', []) if result else []
        else:
            values = []
        for item in values:
            labels = {str(item.get(field) or '').strip().casefold()
                      for field in ('value', 'value_ru', 'value_zh')}
            value_id = item.get('value_id') or item.get('id')
            if key in labels and value_id:
                matches.append({'value_id': value_id, 'value': item.get('value', '')})
                break
    return matches

def _normalize_product_category_ids(product):
    """Prefer the matched Ozon category ids before assembling publish payloads."""
    if not isinstance(product, dict):
        return product

    match = product.get('categoryMatch') or {}
    if not isinstance(match, dict) or not match.get('matched'):
        return product

    desc_id = match.get('description_category_id') or match.get('descriptionCategoryId')
    type_id = match.get('type_id') or match.get('typeId')
    if desc_id and type_id:
        if product.get('descriptionCategoryId') != desc_id or product.get('typeId') != type_id:
            print(f'[发布] 使用 categoryMatch 类目: descriptionCategoryId={desc_id}, typeId={type_id}', flush=True)
        product['descriptionCategoryId'] = desc_id
        product['typeId'] = type_id
    return product

def _get_bilingual_category_attributes(description_category_id, type_id):
    """Load a category schema with Russian and Chinese names keyed by ID."""
    from services.ozon_api import get_category_attributes

    ru_result = get_category_attributes(description_category_id, type_id, language='RU')
    zh_result = get_category_attributes(description_category_id, type_id, language='ZH_HANS')
    ru_attrs = ru_result.get('result', []) if ru_result else []
    zh_attrs = zh_result.get('result', []) if zh_result else []
    ru_by_id = {a.get('id'): a for a in ru_attrs if isinstance(a, dict) and a.get('id')}
    zh_by_id = {a.get('id'): a for a in zh_attrs if isinstance(a, dict) and a.get('id')}
    result = []
    for attr_id in dict.fromkeys(list(ru_by_id) + list(zh_by_id)):
        merged = dict(ru_by_id.get(attr_id) or zh_by_id.get(attr_id) or {})
        merged['name_zh'] = (zh_by_id.get(attr_id) or {}).get('name') or merged.get('name_zh') or ''
        result.append(merged)
    return result

def match_attributes_by_name(product, resolve_large_dictionaries=True):
    """为无 id 的采集属性按名称匹配 Ozon 类目属性，补全 id 和 dictionary_value_id

    扩展采集的 attributes 格式为 [{name, value}]（无 Ozon 属性 id），
    直接提交到后端后 build_ozon_attributes 会因缺少 id 而丢弃这些属性。
    本函数在发布前根据商品的 descriptionCategoryId + typeId 拉取类目属性列表，
    按 name 匹配补全 id，并对字典值属性匹配 dictionary_value_id。

    Args:
        product: 商品对象（将被修改，attributes 字段会被更新）

    Returns:
        dict: { 'matched': int, 'total_no_id': int, 'skipped': int }
    """
    service.normalize_collected_color_skus(product)
    service._normalize_product_category_ids(product)
    desc_cat_id = product.get('descriptionCategoryId')
    type_id = product.get('typeId')
    attrs = product.get('attributes')

    if not isinstance(attrs, list) or not attrs:
        return {'matched': 0, 'total_no_id': 0, 'skipped': 0}
    if not desc_cat_id or not type_id:
        return {'matched': 0, 'total_no_id': 0, 'skipped': 0}

    # 筛选无 id 的属性（需要匹配的）
    no_id_attrs = [a for a in attrs if isinstance(a, dict) and not a.get('id') and a.get('name')]
    # 拉取 Ozon 类目属性列表（带缓存）
    try:
        from services.ozon_api import get_attribute_values_full
        all_attrs = service._get_bilingual_category_attributes(desc_cat_id, type_id)
    except Exception as e:
        print(f'[属性匹配] 拉取类目属性失败: {e}')
        return {'matched': 0, 'total_no_id': len(no_id_attrs), 'skipped': len(no_id_attrs)}

    if not all_attrs:
        return {'matched': 0, 'total_no_id': len(no_id_attrs), 'skipped': len(no_id_attrs)}

    print(f'[属性匹配] 开始匹配 {len(no_id_attrs)} 个无 id 属性（类目属性列表 {len(all_attrs)} 条）')

    matched_count = 0
    matched_no_id_count = 0
    attrs_to_normalize = [
        a for a in attrs
        if isinstance(a, dict) and (a.get('id') or a.get('name'))
    ]
    category_by_id = {a.get('id'): a for a in all_attrs if a.get('id')}
    for attr in attrs_to_normalize:
        had_id = bool(attr.get('id'))
        src_name = attr.get('name', '')
        src_value = attr.get('value', '')

        # 在类目属性列表中按名称匹配
        matched_attr = category_by_id.get(attr.get('id'))
        if not matched_attr:
            src_normalized = str(src_name).lower().strip()
            matched_attr = next((cat_attr for cat_attr in all_attrs if
                src_normalized in {
                    str(cat_attr.get('name') or '').lower().strip(),
                    str(cat_attr.get('name_zh') or '').lower().strip(),
                }
            ), None)
        if not matched_attr:
            for cat_attr in all_attrs:
                if _match_attr_name(src_name, cat_attr.get('name', ''), cat_attr.get('name_zh', '')):
                    matched_attr = cat_attr
                    break

        if not matched_attr:
            print(f'[属性匹配] 未匹配到类目属性: name="{src_name}", value="{str(src_value)[:50]}"')
            continue

        attr_id = matched_attr.get('id')
        attr_dict_id = matched_attr.get('dictionary_id')
        attr_type = matched_attr.get('type', '')
        attr_name = matched_attr.get('name_zh') or matched_attr.get('name', src_name)

        # 补全 id
        attr['id'] = attr_id
        if not attr.get('name') or attr['name'] != attr_name:
            attr['name'] = attr_name

        # 对字典值属性，匹配 dictionary_value_id
        if attr_dict_id and src_value and not (attr.get('dictionary_value_id') or attr.get('dictionary_value_ids')):
            try:
                if attr_id == 85 and not resolve_large_dictionaries:
                    # 品牌字典有数万项。采集保存阶段先持久化 id + 原始文本，
                    # 发布阶段再分页查 ID，避免扩展请求超过 20 秒。
                    matched_count += 1
                    if not had_id:
                        matched_no_id_count += 1
                    continue
                source_values = [v.strip() for v in str(src_value).replace(';', ',').replace('，', ',').split(',') if v.strip()]
                if attr_id == 85:
                    matched_values = _match_large_dictionary_values(
                        desc_cat_id, type_id, attr_id, source_values, dictionary_id=attr_dict_id
                    )
                else:
                    dict_result = get_attribute_values_full(desc_cat_id, type_id, attr_id, language='RU')
                    dict_values = dict_result.get('result', []) if dict_result else []
                    matched_values = [_match_dict_value(value, dict_values) for value in source_values]
                matched_values = [value for value in matched_values if value and value.get('value_id')]
                matched_ids = list(dict.fromkeys(value['value_id'] for value in matched_values))
                if matched_ids:
                    # Keep the collected label for ERP SKU backfill. Ozon uses
                    # dictionary IDs in the payload, but the editor still needs text.
                    attr['sourceValue'] = src_value
                    if matched_attr.get('is_collection') or len(matched_ids) > 1:
                        attr['dictionary_value_ids'] = matched_ids
                    else:
                        attr['dictionary_value_id'] = matched_ids[0]
                    attr.pop('value', None)
                    print(f'[属性匹配] 匹配成功: "{src_name}" → id={attr_id}, dict_ids={matched_ids}')
                    matched_count += 1
                    if not had_id:
                        matched_no_id_count += 1
                else:
                    # 字典属性不能发送任意文本，否则 Ozon 会接受任务但商品信息
                    # 实际丢失。移除无效条目，让必填预填逻辑补合法默认值。
                    attr['_invalid_dictionary_value'] = True
                    print(f'[属性匹配] 属性匹配但字典值未匹配: "{src_name}" → id={attr_id}, value="{str(src_value)[:50]}" (dict_id={attr_dict_id})')
            except Exception as e:
                print(f'[属性匹配] 拉取字典值失败 attr_id={attr_id}: {e}')
                matched_count += 1  # id 已匹配，算成功
        else:
            # 非字典值属性，id 匹配成功即可
            print(f'[属性匹配] 匹配成功: "{src_name}" → id={attr_id}, value="{str(src_value)[:50]}"')
            matched_count += 1
            if not had_id:
                matched_no_id_count += 1

    product['attributes'] = [
        attr for attr in attrs
        if not (isinstance(attr, dict) and attr.pop('_invalid_dictionary_value', False))
    ]
    service.promote_product_color_to_skus(product, resolve_dictionary=resolve_large_dictionaries)
    print(f'[属性匹配] 完成: {matched_no_id_count}/{len(no_id_attrs)} 个无ID属性已匹配')

    return {
        'matched': matched_no_id_count,
        'total_no_id': len(no_id_attrs),
        'skipped': max(0, len(no_id_attrs) - matched_no_id_count),
    }

def build_ozon_attributes(product_attrs):
    """将本地属性格式转换为 Ozon API 要求的 attributes 格式

    支持三种输入格式：
    1. 扁平格式（旧）: [{ id, value, dictionary_value_id }]
    2. 嵌套格式（新，与 Ozon API 一致）: [{ id, name?, values: [{ value?, dictionary_value_id? }] }]
    3. 多选扁平格式: [{ id, dictionary_value_ids: [v1, v2, ...] }]  （性别、颜色等多选字典属性）

    Ozon格式: [{ id, values: [{ value }] | [{ dictionary_value_id }] }]

    注意：采集商品的原始属性可能是 dict 格式（如 {'品牌': '优乐奇'}），
    这是 1688 源属性，不是 Ozon 类目属性，应忽略。
    只有用户在编辑弹窗中填写 Ozon 类目属性后，attributes 才是 list 格式。
    """
    # 非列表格式（如 dict 类型的源属性）直接返回空，不属于 Ozon 类目属性
    if not isinstance(product_attrs, list):
        return []

    # 按属性 ID 聚合，避免采集属性、ERP 编辑属性和 SKU 属性重复写入
    # 同一个字段。Ozon 对重复 id 会返回“Поле указано повторно”。
    by_id = {}
    for attr in product_attrs:
        if not isinstance(attr, dict) or not attr.get('id'):
            continue
        item = {'id': attr['id'], 'values': []}

        # 优先识别嵌套 values 格式（扩展端发送）
        nested_values = attr.get('values')
        if isinstance(nested_values, list):
            for v in nested_values:
                if not isinstance(v, dict):
                    continue
                if v.get('dictionary_value_id'):
                    item['values'].append({'dictionary_value_id': v['dictionary_value_id']})
                elif v.get('value'):
                    item['values'].append({'value': str(v['value'])})
        else:
            # 扁平格式（旧版兼容）
            # 多选字典属性：dictionary_value_ids 数组（性别、多色等多选场景）
            dict_value_ids = attr.get('dictionary_value_ids')
            if isinstance(dict_value_ids, list) and len(dict_value_ids) > 0:
                for vid in dict_value_ids:
                    if vid:
                        item['values'].append({'dictionary_value_id': vid})
            elif attr.get('dictionary_value_id'):
                item['values'].append({'dictionary_value_id': attr['dictionary_value_id']})
            elif attr.get('value'):
                item['values'].append({'value': str(attr['value'])})

        if item['values']:
            target = by_id.setdefault(item['id'], {'id': item['id'], 'values': []})
            seen = {
                (value.get('dictionary_value_id'), str(value.get('value') or ''))
                for value in target['values']
            }
            for value in item['values']:
                signature = (value.get('dictionary_value_id'), str(value.get('value') or ''))
                if signature not in seen:
                    target['values'].append(value)
                    seen.add(signature)
    return list(by_id.values())

def _dictionary_attribute_schema(description_category_id, type_id):
    """类目属性表（{attr_id: schema}，带 6 小时缓存）"""
    if not description_category_id or not type_id:
        return {}
    try:
        attrs = service._get_bilingual_category_attributes(description_category_id, type_id)
    except Exception as exc:
        print(f'[字典修复] 加载类目属性失败: {exc}')
        return {}
    return {
        attr.get('id'): attr
        for attr in (attrs or [])
        if isinstance(attr, dict) and attr.get('id')
    }

def _resolve_dictionary_value_ids(product, attribute_id, dictionary_id, text):
    """把一段文本解析成若干个 dictionary_value_id（颜色类可能多选）"""
    desc_cat_id = (product or {}).get('descriptionCategoryId')
    type_id = (product or {}).get('typeId')
    if str(attribute_id) == '85':
        matches = _match_large_dictionary_values(desc_cat_id, type_id, attribute_id, [text],
                                                 dictionary_id=dictionary_id)
        return [str(match['value_id']) for match in matches], [] if matches else [str(text)]
    texts = service._split_dictionary_color_values(text) if str(attribute_id) == '10096' else [str(text)]
    resolved = []
    unresolved = []
    for candidate in texts:
        candidate = str(candidate or '').strip()
        if not candidate:
            continue
        value_id = service._find_color_id(
            candidate,
            description_category_id=desc_cat_id,
            type_id=type_id,
            attribute_id=attribute_id,
            dictionary_id=dictionary_id,
        )
        if value_id:
            if str(value_id) not in resolved:
                resolved.append(str(value_id))
        else:
            unresolved.append(candidate)
    return resolved, unresolved

def repair_dictionary_attribute_values(items, product=None):
    """提交前修复字典属性的纯文本值

    Ozon 的字典属性（如 Цвет товара / 10096）只接受 dictionary_value_id。
    采集来的值经常是纯文本（例如 "1: 100 SU-57数码迷彩"），直接提交会被
    Payload 校验拦下：`字典属性 Цвет товара 缺少 dictionary_value_id`。

    本函数对 item 级与 sources 级属性统一再解析一次：
    - 能解析 → 换成 dictionary_value_id
    - 解析不到 → 丢弃该值，并把提示写进 item['_payload_warnings']，
      由发布流程汇总展示，而不是让整单静默失败

    Returns:
        list[str]: 无法匹配字典的属性值说明
    """
    product = product or {}
    schema = service._dictionary_attribute_schema(
        product.get('descriptionCategoryId'), product.get('typeId')
    )
    if not schema:
        return []

    dropped = []

    def repair_attrs(attrs, where):
        if not isinstance(attrs, list):
            return attrs
        repaired = []
        for attr in attrs:
            if not isinstance(attr, dict) or not attr.get('id'):
                repaired.append(attr)
                continue
            attr_schema = schema.get(attr.get('id')) or {}
            dictionary_id = attr_schema.get('dictionary_id')
            values = attr.get('values') if isinstance(attr.get('values'), list) else []
            if not dictionary_id:
                repaired.append(attr)
                continue

            fixed = []
            for value in values:
                if not isinstance(value, dict):
                    continue
                if value.get('dictionary_value_id'):
                    fixed.append({'dictionary_value_id': value['dictionary_value_id']})
                    continue
                text = str(value.get('value') or '').strip()
                if not text:
                    continue
                resolved, unresolved = _resolve_dictionary_value_ids(
                    product, attr.get('id'), dictionary_id, text
                )
                for value_id in resolved:
                    fixed.append({'dictionary_value_id': value_id})
                for candidate in unresolved:
                    dropped.append(
                        f'{attr_schema.get("name") or attr.get("id")}="{candidate}"'
                    )
                    print(
                        f'[字典修复] {where} 属性 {attr.get("id")} 的值 "{candidate}" '
                        f'不在字典 {dictionary_id} 中，已丢弃',
                        flush=True,
                    )

            unique, seen = [], set()
            for value in fixed:
                signature = str(value.get('dictionary_value_id'))
                if signature in seen:
                    continue
                seen.add(signature)
                unique.append(value)
            if unique:
                attr['values'] = unique
                repaired.append(attr)
            # 没有合法值的属性不提交（空 values 会被 Ozon 拒绝）
        return repaired

    for item in items or []:
        if not isinstance(item, dict):
            continue
        item_dropped = []
        if isinstance(item.get('attributes'), list):
            before = len(dropped)
            item['attributes'] = repair_attrs(item['attributes'], 'item')
            item_dropped.extend(dropped[before:])
        for source in item.get('sources') or []:
            if not isinstance(source, dict):
                continue
            if isinstance(source.get('attributes'), list):
                before = len(dropped)
                source['attributes'] = repair_attrs(source['attributes'], 'source')
                item_dropped.extend(dropped[before:])
        if item_dropped:
            existing = item.get('_payload_warnings') or []
            item['_payload_warnings'] = list(dict.fromkeys(existing + item_dropped))

    return list(dict.fromkeys(dropped))

# 品牌属性关键词（用于按 name 查重，防止扫描器提取的品牌被默认"无品牌"覆盖）
BRAND_KEYWORDS = ('品牌', 'бренд', 'brand', 'производитель')

def _is_no_brand_value(value):
    text = str(value or '').strip().lower()
    return not text or text in ('无品牌', 'нет бренда', 'none', 'copy', 'no brand')

def prefill_required_attributes(product):
    """为商品预填 Ozon 类目必填属性的默认值

    根据商品的 descriptionCategoryId + typeId，拉取该类目的属性列表，
    对必填属性尝试自动填充常见默认值（如品牌、年份、型号名等）。

    Args:
        product: 商品对象（将被修改，添加 attributes 字段）

    Returns:
        dict: {
            'prefilled': int,           # 已预填的属性数
            'required_remaining': list, # 仍需手动填写的必填属性
            'all_required': int,        # 必填属性总数
        }
    """
    desc_cat_id = product.get('descriptionCategoryId')
    type_id = product.get('typeId')
    if not desc_cat_id or not type_id:
        return {'prefilled': 0, 'required_remaining': [], 'all_required': 0}

    try:
        all_attrs = service._get_bilingual_category_attributes(desc_cat_id, type_id)
    except Exception as e:
        print(f'[属性预填] 拉取类目属性失败: {e}')
        return {'prefilled': 0, 'required_remaining': [], 'all_required': 0, 'error': str(e)}

    # 筛选必填属性
    required_attrs = [a for a in all_attrs if a.get('is_required') or a.get('required')]

    # 通用必填属性默认值（配置化，可在 data/category_mapping_general.py 调整）
    from data.category_mapping_general import resolve_default_value

    # 现有属性（可能是 dict 格式的 1688 源属性，或扫描器添加的无 id 条目）
    existing_attrs = product.get('attributes', [])
    existing_attr_ids = set()
    existing_attr_names = set()  # 已有属性名（小写），用于品牌等无 id 属性的查重
    existing_brand_value = None  # 扫描器提取的真实品牌值
    if isinstance(existing_attrs, list):
        for a in existing_attrs:
            if not isinstance(a, dict):
                continue
            if a.get('id'):
                existing_attr_ids.add(a.get('id'))
            name = (a.get('name') or '').strip()
            if name:
                existing_attr_names.add(name.lower())
                # 记录扫描器提取的品牌值（无 id 但有 name + value 的品牌条目）
                name_lower = name.lower()
                if any(kw in name_lower for kw in BRAND_KEYWORDS):
                    val = (a.get('value') or '').strip()
                    if not _is_no_brand_value(val):
                        existing_brand_value = val

    # 尝试预填
    prefilled_attrs = list(existing_attrs) if isinstance(existing_attrs, list) else []
    prefilled_count = 0
    remaining = []

    for attr in required_attrs:
        attr_id = attr.get('id')
        if attr_id in existing_attr_ids:
            continue  # 已有值（按 id 匹配）

        attr_name = attr.get('name', '') or ''
        attr_name_zh = attr.get('name_zh', '') or attr_name
        attr_name_lower = attr_name.lower()
        attr_name_zh_lower = attr_name_zh.lower()

        # 品牌类属性：按 name 查重，防止扫描器提取的真实品牌被默认"无品牌"覆盖
        is_brand_attr = any(kw in attr_name_lower or kw in attr_name_zh_lower for kw in BRAND_KEYWORDS)
        if is_brand_attr:
            # 扫描器已添加品牌条目（无 id 但有 name）→ 跳过预填默认值
            if any(any(kw in n for kw in BRAND_KEYWORDS) for n in existing_attr_names):
                continue
            # 商品本身已有真实品牌字段 → 跳过预填默认值
            product_brand = (product.get('brand') or '').strip()
            if not _is_no_brand_value(product_brand):
                continue

        # 只自动填写能从商品自身确定的字段。材质、颜色、产地、年份等
        # 不能跨类目猜默认值，否则任务虽然提交成功，商品信息却是错误的。
        is_model_attr = any(
            keyword.lower() in (attr_name + ' ' + attr_name_zh).lower()
            for keyword in service._MODEL_ATTR_KEYWORDS
        )
        if is_brand_attr or is_model_attr:
            default_val = resolve_default_value(attr_name, attr_name_zh, product)
        else:
            default_val = None

        if default_val:
            # 品牌类属性：若已有真实品牌值，用真实品牌而非默认"无品牌"
            if is_brand_attr and existing_brand_value:
                default_val = existing_brand_value
            prefilled_attrs.append({
                'id': attr_id,
                'name': attr_name_zh,
                'value': default_val,
                '_prefilled': True,  # 标记为预填，前端可高亮提示
            })
            prefilled_count += 1
        else:
            remaining.append({
                'id': attr_id,
                'name': attr_name_zh,
                'description': attr.get('description', ''),
                'type': attr.get('type', ''),
                'dictionary_id': attr.get('dictionary_id'),
            })

    # 更新商品的 attributes
    if prefilled_count > 0:
        product['attributes'] = prefilled_attrs

    return {
        'prefilled': prefilled_count,
        'required_remaining': remaining,
        'all_required': len(required_attrs),
    }
