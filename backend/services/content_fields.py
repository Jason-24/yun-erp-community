"""Keep Ozon's plain annotation separate from its structured Rich Content document."""
import html
import json
import re


def rich_document(raw):
    value = raw
    for _ in range(3):
        if not isinstance(value, str):
            break
        try:
            value = json.loads(value.strip())
        except (ValueError, TypeError):
            return None
    return value if isinstance(value, dict) and isinstance(value.get('content'), list) else None


def annotation_text(raw):
    """Extract visible text, preserving paragraphs and inline text runs, never JSON keys."""
    document = rich_document(raw)
    if document is None:
        if not isinstance(raw, str):
            return ''
        text = raw
        # A broken Rich Content document must not be displayed as an annotation either.
        if text.lstrip().startswith(('{', '[')) and re.search(r'"(?:widgetName|content|version)"\s*:', text):
            return ''
    else:
        skip = {'widgetName', 'type', 'version', 'src', 'srcMobile', 'url', 'href', 'link',
                'image', 'images', 'video', 'videos', 'poster', 'cover', 'preview', 'alt',
                'size', 'align', 'color', 'theme', 'padding', 'gapSize', 'width', 'height',
                'widthMobile', 'heightMobile', 'id', 'sku', 'productId', 'background', 'extraMetadata'}

        def walk(node, depth=0):
            if depth > 40:
                return ''
            if isinstance(node, str):
                return node
            if isinstance(node, list):
                if all(isinstance(child, str) for child in node):
                    return '\n'.join(node)
                return '\n'.join(filter(None, (walk(child, depth + 1) for child in node)))
            if not isinstance(node, dict):
                return ''
            if node.get('type') == 'br':
                return '\n'
            if isinstance(node.get('items'), list):
                return ''.join(walk(child, depth + 1) for child in node['items'])
            if node.get('type') in ('text', 'link') and isinstance(node.get('content'), str):
                return node['content']
            return '\n'.join(filter(None, (walk(value, depth + 1) for key, value in node.items() if key not in skip)))

        text = walk(document['content'])
    text = re.sub(r'<\s*(?:br\s*/?|/p|/div|/li)\s*>', '\n', text, flags=re.I)
    text = re.sub(r'<\s*/?\s*[a-zA-Z][^>]*>', '', text)
    return html.unescape(text).replace('\r\n', '\n').replace('\r', '\n').strip()


def repair_editor_content(product):
    """Repair a loaded editor copy; keep the saved draft untouched until the user saves."""
    attributes = [attr for attr in product.get('attributes', []) if isinstance(attr, dict)] if isinstance(product.get('attributes'), list) else []
    annotation = next((attr.get('value') or next((row.get('value') for row in (attr.get('values') or []) if isinstance(row, dict)), '')
                       for attr in attributes if str(attr.get('id')) == '4191'), '')
    explicit_rich = next((attr.get('value') or next((row.get('value') for row in (attr.get('values') or []) if isinstance(row, dict)), '')
                          for attr in attributes if str(attr.get('id')) == '11254'), '')
    source = next((value for value in (explicit_rich, product.get('richContent'), product.get('description'), annotation)
                   if rich_document(value)), None)
    if source:
        product['richContent'] = json.dumps(rich_document(source), ensure_ascii=False)
        if not explicit_rich:
            attributes = [*attributes, {'id': 11254, 'value': product['richContent']}]
    plain = annotation_text(product.get('plainDescription')) or annotation_text(annotation) or annotation_text(product.get('description')) or annotation_text(source)
    product['description'] = plain
    product['plainDescription'] = plain
    fixed = []
    for attr in attributes:
        if str(attr.get('id')) == '4191':
            attr = {**attr, 'value': plain, 'values': [{'value': plain}] if plain else []}
        fixed.append(attr)
    product['attributes'] = fixed
    return product
