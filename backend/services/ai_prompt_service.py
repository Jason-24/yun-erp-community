"""
AI 提示词配置服务

管理生成与预览共用的提示词。

存储：与 AI 提供商配置共用 SQLite app_settings 的 prompts 字段
结构：
    prompts: {
        "<content_type>": {
            "system": "系统提示词，支持 {platform} {language} 等占位符",
            "user":   "用户提示词，必须包含 {text} 占位符",
            "enabled": true,
            "updated_at": "2026-01-01T00:00:00"
        }
    }

可用占位符（渲染时替换）：
    {text}       用户输入文本（user 中必须包含）
    {platform}   平台名，默认 ozon
    {language}   语言代码，默认 ru
    {lang_name}  语言中文名，如「俄语」
"""
import re
from datetime import datetime

from services.ai_config_service import _load_config, _save_config

# 生成类型 → 展示名
CONTENT_TYPES = {
    'title': '商品标题',
    'description': '商品描述',
    'keywords': '搜索关键词',
    'translate': '文本翻译',
    'custom': '自定义生成',
}

# 占位符说明（供前端展示）
PLACEHOLDERS = [
    {'key': '{text}', 'desc': '用户输入的商品信息文本（用户提示词中必须包含）'},
    {'key': '{platform}', 'desc': '目标平台，默认 ozon'},
    {'key': '{language}', 'desc': '语言代码，如 ru / en / zh'},
    {'key': '{lang_name}', 'desc': '语言中文名，如 俄语 / 英语'},
]

# 未配置或暂时停用自定义模板时，使用内置提示词。
DEFAULT_PROMPTS = {
    'title': {
        'system': (
            '你是专业的跨境电商文案专家，擅长为 {platform} 平台生成吸引买家的商品标题。'
            '根据所给事实写一个简洁的标题，保留品牌、型号和规格，不编造参数或促销信息，不超过 200 字符。'
            '请用{lang_name}输出，仅返回标题文本，不要加任何前缀说明。'
        ),
        'user': '请为以下商品生成一个优化的商品标题：\n{text}',
        'enabled': True,
    },
    'description': {
        'system': (
            '你是专业的跨境电商文案专家，擅长为 {platform} 平台撰写商品描述。'
            '仅依据给出的事实介绍用途、卖点和规格，保留数字与单位。不要虚构材质、认证或售后承诺。使用纯文本，不含 HTML、外链，不超过 6000 字符。'
            '请用{lang_name}输出，仅返回描述文本。'
        ),
        'user': '请为以下商品生成详细的商品描述：\n{text}',
        'enabled': True,
    },
    'keywords': {
        'system': (
            '你是跨境电商 SEO 专家，擅长为 {platform} 平台提取搜索关键词。'
            '关键词应覆盖产品核心词、长尾词、关联词等，用逗号分隔。'
            '请用{lang_name}输出，仅返回关键词列表。'
        ),
        'user': '请为以下商品推荐 10-15 个搜索关键词：\n{text}',
        'enabled': True,
    },
    'translate': {
        'system': (
            '你是专业翻译，擅长电商文案翻译。请将用户提供的文本翻译为{lang_name}。'
            '保持原文格式、品牌、型号、数量和单位，仅返回翻译结果。'
        ),
        'user': '请翻译以下文本：\n{text}',
        'enabled': True,
    },
    'custom': {
        'system': '你是专业的电商文案助手。按用户指令用{lang_name}输出，不编造商品事实。',
        'user': '{text}',
        'enabled': True,
    },
}


def get_prompts():
    """读取提示词配置，缺失的类型用默认值补齐

    Returns:
        dict: { content_type: { system, user, enabled, updated_at, isDefault } }
    """
    config = _load_config()
    stored = config.get('prompts') or {}
    if not isinstance(stored, dict):
        stored = {}

    result = {}
    for content_type, default in DEFAULT_PROMPTS.items():
        item = stored.get(content_type) or {}
        system = item.get('system')
        user = item.get('user')
        result[content_type] = {
            'contentType': content_type,
            'label': CONTENT_TYPES[content_type],
            'system': system if isinstance(system, str) and system.strip() else default['system'],
            'user': user if isinstance(user, str) and user.strip() else default['user'],
            'enabled': item.get('enabled', True) if isinstance(item.get('enabled'), bool) else True,
            'updatedAt': item.get('updated_at') or '',
            # 与默认值完全一致时标记为默认，前端可提示「使用默认」
            'isDefault': (
                (system if isinstance(system, str) and system.strip() else default['system']) == default['system']
                and (user if isinstance(user, str) and user.strip() else default['user']) == default['user']
            ),
        }
    return result


def render_prompt(content_type, text, params, template=None):
    """Render once so braces inside product text remain literal."""
    if content_type not in DEFAULT_PROMPTS:
        raise ValueError('不支持的 AI 生成类型')
    if template is None:
        template = get_prompts()[content_type]
    if template.get('enabled') is False:
        template = DEFAULT_PROMPTS[content_type]
    if not template['system'].strip() or '{text}' not in template['user']:
        raise ValueError('请填写系统提示词，并在用户提示词中保留 {text}')
    language = params.get('language') or 'ru'
    languages = {'ru': '俄语', 'en': '英语', 'de': '德语', 'zh': '中文'}
    values = {
        'text': text, 'language': language,
        'lang_name': languages.get(language, language),
        'platform': params.get('platform') or 'ozon',
    }

    def render(source):
        return re.sub(r'\{(text|language|lang_name|platform)\}', lambda m: values[m[1]], source.strip())

    return render(template['system']), render(template['user'])


def update_prompts(updates):
    """批量保存提示词配置

    Args:
        updates: dict，{ content_type: { system?, user?, enabled? } }

    Returns:
        dict: 保存后的完整提示词配置

    Raises:
        ValueError: 内容不合法（空提示词、user 缺少 {text} 等）
    """
    if not isinstance(updates, dict) or not updates:
        raise ValueError('无有效更新内容')

    invalid_types = [k for k in updates if k not in CONTENT_TYPES]
    if invalid_types:
        raise ValueError(f'未知的生成类型: {", ".join(invalid_types)}')

    config = _load_config()
    stored = config.get('prompts')
    if not isinstance(stored, dict):
        stored = {}

    now = datetime.now().isoformat()
    for content_type, payload in updates.items():
        if not isinstance(payload, dict):
            raise ValueError(f'{content_type} 的配置格式不正确')

        current = stored.get(content_type) or {}
        default = DEFAULT_PROMPTS[content_type]

        system = payload.get('system', current.get('system', default['system']))
        user = payload.get('user', current.get('user', default['user']))
        enabled = payload.get('enabled', current.get('enabled', True))

        if not isinstance(system, str) or not isinstance(user, str) or not isinstance(enabled, bool):
            raise ValueError('提示词格式不正确')
        system = system.strip()
        user = (user or '').strip()

        if not system:
            raise ValueError(f'「{CONTENT_TYPES[content_type]}」的系统提示词不能为空')
        if not user:
            raise ValueError(f'「{CONTENT_TYPES[content_type]}」的用户提示词不能为空')
        # {text} 是唯一无法自动补齐的占位符，缺了 AI 就收不到商品内容
        if '{text}' not in user:
            raise ValueError(f'「{CONTENT_TYPES[content_type]}」的用户提示词必须包含 {{text}} 占位符')

        stored[content_type] = {
            'system': system,
            'user': user,
            'enabled': bool(enabled),
            'updated_at': now,
        }

    config['prompts'] = stored
    _save_config(config)
    return get_prompts()


def reset_prompts(content_types=None):
    """重置提示词为默认值

    Args:
        content_types: 要重置的类型列表；为空则重置全部

    Returns:
        dict: 保存后的完整提示词配置
    """
    config = _load_config()
    stored = config.get('prompts')
    if not isinstance(stored, dict):
        stored = {}

    targets = content_types or list(CONTENT_TYPES.keys())
    invalid = [t for t in targets if t not in CONTENT_TYPES]
    if invalid:
        raise ValueError(f'未知的生成类型: {", ".join(invalid)}')

    for content_type in targets:
        stored.pop(content_type, None)

    config['prompts'] = stored
    _save_config(config)
    return get_prompts()
