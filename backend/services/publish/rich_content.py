# Modified by Yun-ERP maintainers. Rebuilt from the readable source at 3611402.
"""Yun-ERP publishing: rich content."""
import json
import re
from services.content_fields import annotation_text, rich_document


RICH_CONTENT_ATTRIBUTE_ID = 11254

# 简介（Аннотация）固定属性 ID。Ozon 把它归到 field=description，
# 审核规则同 description：不能全是拉丁字母、不能带 HTML/外链、≤6000 字符。
ANNOTATION_ATTRIBUTE_ID = 4191

RICH_CONTENT_ATTRIBUTE_IDS = (RICH_CONTENT_ATTRIBUTE_ID,)

# Ozon 简介长度上限（Аннотация）
ANNOTATION_MAX_LENGTH = 6000

# Ozon schema（backend/utils/RichContent/schema.json）允许的 version 只有
# 数字 0.2 / 0.3；字符串 "1"、"0.3" 都会被判
# "Rich-контент JSON не соответствует шаблону"。
RICH_CONTENT_VERSION = 0.3

RICH_ALLOWED_WIDGETS = {
    'raTextBlock', 'raShowcase', 'raVideo', 'raTable', 'list',
    'raTextBlockV02', 'raImage',
}

def _push_item_warning(item, message):
    """给 item 挂内部警告（提交前会被剥除）"""
    if not isinstance(item, dict) or not message:
        return
    warnings = item.get('_payload_warnings')
    if not isinstance(warnings, list):
        warnings = []
    if message not in warnings:
        warnings.append(message)
    item['_payload_warnings'] = warnings

# 从富文本 JSON 里挖正文时，这些键存的是样式枚举 / ID / 链接，不是买家可见文字
_RICH_TEXT_SKIP_KEYS = {
    'widgetName', 'type', 'size', 'color', 'theme', 'padding', 'gapSize',
    'align', 'width', 'height', 'layout', 'variant', 'orientation', 'background',
    'src', 'url', 'href', 'link', 'videoUrl', 'imageUrl', 'preview', 'cover',
    'image', 'images', 'video', 'videos', 'poster', 'aspectRatio', 'borderRadius',
    'id', 'ids', 'version', 'productId', 'productIds', 'sku', 'skus', 'offerId',
    'barcode', 'price', 'currency', 'value_id', 'dictionaryValueId',
}

def _rich_content_visible_text(raw, _depth=0):
    """从富文本 JSON 里提取“买家看得到的文字”；非 JSON 按纯文本返回

    Ozon 审核只看渲染后的文字，因此体检前必须把 Rich-контент JSON 拆成纯文本，
    否则会把 widgetName / 样式枚举当成内容，误报“全是拉丁字母”。
    """
    if raw is None or _depth > 40:
        return ''
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return ''
        if text[0] in '{[':
            try:
                return _rich_content_visible_text(json.loads(text), _depth + 1)
            except (TypeError, ValueError):
                return text
        return text

    chunks = []

    def walk(node, depth):
        if depth > 40:
            return
        if isinstance(node, str):
            chunks.append(node)
        elif isinstance(node, (int, float)):
            chunks.append(str(node))
        elif isinstance(node, list):
            for child in node:
                walk(child, depth + 1)
        elif isinstance(node, dict):
            for key, value in node.items():
                if key in _RICH_TEXT_SKIP_KEYS:
                    continue
                walk(value, depth + 1)

    walk(raw, _depth)
    joined = ' '.join(part.strip() for part in chunks if part and part.strip())
    return re.sub(r'\s+', ' ', joined).strip()

_CYRILLIC_LETTER_RE = re.compile('[\u0400-\u04FF]')

_LATIN_LETTER_RE = re.compile('[A-Za-z]')

_CJK_RE = re.compile('[\u4e00-\u9fff]')

_HTML_TAG_RE = re.compile(r'<\s*/?\s*[a-zA-Z][^>]{0,80}>')

_URL_RE = re.compile(r'https?://|www\.', re.I)

def describe_annotation_problems(text):
    """体检简介文字，返回 Ozon 审核会挑出来的问题

    Ozon 对 Аннотация（4191 / field=description）的硬性要求：
    - 不能全是拉丁字母，否则报 DESCRIPTION_DECLINE
      「Описание товара полностью на латинице」
    - 不能带 HTML 标签（Rich-контент JSON 除外，已剥离）、不能放外链
    - 长度 1~6000 字符
    """
    problems = []
    cleaned = (text or '').strip()
    if not cleaned:
        return ['简介为空：Ozon 要求 Аннотация 至少有内容，请先在富文本里写俄文介绍']

    if len(cleaned) > ANNOTATION_MAX_LENGTH:
        problems.append(
            f'简介 {len(cleaned)} 字符，超过 Ozon 上限 {ANNOTATION_MAX_LENGTH}，会被截断或拒收'
        )
    if _HTML_TAG_RE.search(cleaned):
        problems.append('简介里有 HTML 标签：Ozon 只接受纯文本或 Rich-контент JSON，HTML 会被拒')
    if _URL_RE.search(cleaned):
        problems.append('简介里有链接：Ozon 不允许在描述里放外链，审核会退回')

    if not _CYRILLIC_LETTER_RE.search(cleaned):
        if _LATIN_LETTER_RE.search(cleaned):
            sample = cleaned[:40]
            problems.append(
                '简介里没有任何俄文字母（Ozon 会报 DESCRIPTION_DECLINE'
                '「Описание товара полностью на латинице」），'
                f'请改成俄文；当前开头：「{sample}」'
            )
        elif _CJK_RE.search(cleaned):
            problems.append(
                '简介是中文：Ozon 只接受俄文（西里尔字母），'
                f'当前开头：「{cleaned[:40]}」'
            )
    return problems

def _normalize_rich_version(raw_version):
    """把任意 version 值归一化为 Ozon 认可的数字 0.3 / 0.2"""
    if isinstance(raw_version, str):
        try:
            raw_version = float(raw_version.strip())
        except (TypeError, ValueError):
            return RICH_CONTENT_VERSION
    try:
        number = float(raw_version)
    except (TypeError, ValueError):
        return RICH_CONTENT_VERSION
    if abs(number - 0.2) < 1e-9:
        return 0.2
    return RICH_CONTENT_VERSION

def normalize_rich_content_json(raw):
    """把 Rich-контент JSON 归一化为 Ozon schema 接受的形式

    Ozon 校验失败时的提示只有一句
    `Rich-контент JSON не соответствует шаблону`，因此这里主动修：
    - version 改成数字 0.3（字符串 "1"/"0.3" 不合法）
    - content 必须是数组，widget 必须有 widgetName 且在允许清单内
    - 去掉没有任何内容的 widget（raTextBlock 既无 title 又无 text）

    Args:
        raw: JSON 字符串或 dict

    Returns:
        (normalized_json_text, warnings)：无法修复时返回 ('', [...])。
    """
    warnings = []
    data = raw
    if isinstance(data, str):
        text = data.strip()
        if not text:
            return '', []
        try:
            data = json.loads(text)
        except (TypeError, ValueError):
            return '', ['富文本内容不是合法 JSON，已跳过（不发送给 Ozon）']
    if isinstance(data, str):
        return normalize_rich_content_json(data)
    if not isinstance(data, dict):
        return '', ['富文本内容不是 JSON 对象，已跳过（不发送给 Ozon）']

    content = data.get('content')
    if not isinstance(content, list):
        return '', ['富文本 JSON 缺少 content 数组，已跳过（不发送给 Ozon）']

    version = _normalize_rich_version(data.get('version'))
    if data.get('version') != version:
        warnings.append(
            f'富文本 JSON 的 version={data.get("version")!r} 不符合 Ozon 模板，'
            f'已自动改为 {version}'
        )

    kept = []
    for widget in content:
        if not isinstance(widget, dict):
            continue
        name = str(widget.get('widgetName') or '').strip()
        if not name:
            warnings.append('富文本里有 widget 缺少 widgetName，已移除')
            continue
        if name not in RICH_ALLOWED_WIDGETS:
            warnings.append(f'富文本 widgetName "{name}" 不是 Ozon 支持的模块，已移除')
            continue
        if name == 'raTextBlock' and not (widget.get('title') or widget.get('text')):
            warnings.append('富文本里的文字模块既无标题也无正文，已移除')
            continue
        kept.append(widget)

    if not kept:
        return '', warnings + ['富文本内容为空，已跳过（不发送给 Ozon）']

    try:
        normalized = json.dumps(
            {'content': kept, 'version': version},
            ensure_ascii=False,
            separators=(',', ':'),
        )
    except (TypeError, ValueError):
        return '', warnings + ['富文本内容无法序列化，已跳过（不发送给 Ozon）']
    return normalized, warnings

def normalize_rich_content_attribute_values(items):
    """11254 is structured Rich Content; 4191 and description are always plain text.

    Recover legacy JSON annotations into 11254 without replacing a valid explicit
    rich document. This boundary also protects old drafts and split SKU payloads.
    """
    warnings = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        attrs = item.get('attributes') if isinstance(item.get('attributes'), list) else []
        fixed, annotation_values, legacy, found = [], [], [], []
        raw_description = item.get('description')
        plain = annotation_text(raw_description)
        if rich_document(raw_description):
            legacy.append(raw_description)
        has_rich = False
        for attr in attrs:
            if not isinstance(attr, dict):
                continue
            attr_id = str(attr.get('id'))
            if attr_id not in ('11254', '4191'):
                fixed.append(attr)
                continue
            values = attr.get('values') if isinstance(attr.get('values'), list) else []
            normalized_values = []
            for value in values:
                if not isinstance(value, dict):
                    continue
                raw = value.get('value')
                if attr_id == '4191':
                    annotation_values.append(annotation_text(raw))
                    if rich_document(raw):
                        legacy.append(raw)
                else:
                    normalized, messages = normalize_rich_content_json(raw)
                    found.extend(messages)
                    if normalized:
                        normalized_values.append({'value': normalized})
            if attr_id == '11254' and normalized_values:
                fixed.append({**attr, 'values': normalized_values})
                has_rich = True
        if not has_rich:
            for raw in legacy:
                normalized, messages = normalize_rich_content_json(raw)
                found.extend(messages)
                if normalized:
                    fixed.append({'id': 11254, 'values': [{'value': normalized}]})
                    has_rich = True
                    break
        if not plain:
            plain = '\n\n'.join(filter(None, annotation_values))
        if not plain and has_rich:
            rich_attr = next(attr for attr in fixed if str(attr.get('id')) == '11254')
            plain = annotation_text(rich_attr['values'][0]['value'])
        if plain:
            item['description'] = plain
            fixed.append({'id': 4191, 'values': [{'value': plain}]})
        else:
            item.pop('description', None)
        item['attributes'] = fixed
        for message in found:
            _push_item_warning(item, message)
        warnings.extend(found)
    return list(dict.fromkeys(warnings))
