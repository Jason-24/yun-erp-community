"""
AI 模型配置服务
统一管理所有 AI 提供商的 API 配置，整个系统共用一份配置。
配置持久化到 SQLite，前端通过模型管理页面进行设置。
"""
import json
import os
from datetime import datetime
from db import query, execute
from utils.security import encrypt_secret, decrypt_secret

# 内置预设模板：仅作为「添加模型」弹窗的快捷填充模板，不再自动写入配置。
# 用户只有点「添加模型」确认后，才会真正创建对应提供商。
_PRESET_PROVIDERS = {
    'deepseek': {
        'name': 'DeepSeek',
        'api_key': '',
        'base_url': 'https://api.deepseek.com/v1',
        'model': 'deepseek-chat',
        'enabled': True,
        'description': '深度求索 - 性价比高，中文理解强',
    },
    'qwen': {
        'name': '通义千问',
        'api_key': '',
        'base_url': 'https://dashscope.aliyuncs.com/compatible-mode/v1',
        'model': 'qwen-plus',
        'enabled': True,
        'description': '阿里云通义千问 - 阿里旗下大模型',
    },
    'openai': {
        'name': 'OpenAI',
        'api_key': '',
        'base_url': 'https://api.openai.com/v1',
        'model': 'gpt-4o-mini',
        'enabled': False,
        'description': 'OpenAI GPT 系列 - 需要海外网络',
    },
    'custom': {
        'name': '自定义',
        'api_key': '',
        'base_url': '',
        'model': '',
        'enabled': False,
        'description': '任何 OpenAI 兼容接口',
    },
}


# 配置结构版本：2 = 不再自动预置提供商（v1 会凭空生成 4 张空卡片）
_CONFIG_SCHEMA_VERSION = 2


def _env_seeded_providers():
    """根据 .env 中已填写的 Key 生成初始提供商

    只有在 .env 里确实配置了 DEEPSEEK_API_KEY / QWEN_API_KEY 时才会创建，
    否则保持空配置，避免页面上一堆未配置的占位卡片。
    """
    providers = {}
    env_map = (('deepseek', 'DEEPSEEK_API_KEY'), ('qwen', 'QWEN_API_KEY'))
    for key, env_name in env_map:
        env_key = (os.environ.get(env_name) or '').strip()
        if not env_key:
            continue
        item = _clone_one(_PRESET_PROVIDERS[key])
        item['api_key'] = env_key
        providers[key] = item

    active = (os.environ.get('AI_PROVIDER') or '').strip()
    if active not in providers:
        active = next(iter(providers), '')
    return active, providers


def _migrate_config(config):
    """老配置迁移：清掉历史上自动预置、且从未配置过的内置提供商

    v1 时代每次加载都会补齐 4 个预设提供商（api_key 为空），导致模型管理页
    默认显示 4 张「未配置」卡片。升级后只保留用户真正配置过（有 api_key）的条目。

    Returns:
        bool: 是否发生了修改
    """
    if int(config.get('schema_version') or 1) >= _CONFIG_SCHEMA_VERSION:
        return False

    providers = config.get('providers')
    if not isinstance(providers, dict):
        providers = {}
        config['providers'] = providers

    for key in list(providers.keys()):
        if key not in _PRESET_PROVIDERS:
            continue
        provider = providers.get(key) or {}
        if not str(provider.get('api_key') or '').strip():
            providers.pop(key, None)

    # 激活项被移除或已失效时，回退到第一个可用提供商
    if config.get('active_provider') not in providers:
        config['active_provider'] = next(iter(providers), '')

    config['schema_version'] = _CONFIG_SCHEMA_VERSION
    return True


def _load_config():
    """加载数据库配置

    默认配置为空：不预置任何提供商。提供商由用户在「模型管理」页通过
    「添加模型」创建（可选用内置模板快速填充），见 list_preset_templates()。
    """
    row = query("SELECT data FROM app_settings WHERE key = 'ai_models'", one=True)
    if row is None:
        active, providers = _env_seeded_providers()
        config = {
            'schema_version': _CONFIG_SCHEMA_VERSION,
            'active_provider': active,
            'providers': providers,
            'prompts': {},
            'updated_at': datetime.now().isoformat(),
        }
        _save_config(config)
        return config
    config = json.loads(row['data'])
    if not isinstance(config.get('providers'), dict):
        config['providers'] = {}
    if _migrate_config(config):
        _save_config(config)
    return config


def list_preset_templates():
    """列出内置预设模板（供「添加模型」弹窗快捷填充）

    模板本身不会写入配置，只有用户确认添加后才会真正创建提供商。
    """
    templates = []
    for key, preset in _PRESET_PROVIDERS.items():
        item = _clone_one(preset)
        item['key'] = key
        item['api_key'] = ''  # 模板不携带任何 Key
        templates.append(item)
    return templates


def _clone_one(item):
    """深拷贝单个项"""
    return json.loads(json.dumps(item))


def _save_config(config):
    """Save configuration, preserving encrypted keys and propagating write failures."""
    config['updated_at'] = datetime.now().isoformat()
    stored = _clone_one(config)
    for provider in stored.get('providers', {}).values():
        if provider.get('api_key'):
            provider['api_key'] = encrypt_secret(provider['api_key'])
    execute(
        "INSERT INTO app_settings (key, data) VALUES ('ai_models', ?) "
        "ON CONFLICT(key) DO UPDATE SET data = excluded.data, updated_at = datetime('now')",
        (json.dumps(stored, ensure_ascii=False, allow_nan=False),),
    )


def get_ai_config():
    """获取当前生效的 AI 提供商配置

    返回:
        dict: { api_key, base_url, model, provider, name }
    """
    config = _load_config()
    provider_key = config.get('active_provider') or ''
    providers = config.get('providers', {})

    provider = providers.get(provider_key, {})
    if not provider or not provider.get('enabled', True):
        return {
            'provider': provider_key,
            'name': '',
            'api_key': '',
            'base_url': '',
            'model': '',
        }

    return {
        'provider': provider_key,
        'name': provider.get('name', ''),
        # 落盘为密文，对外统一解密（兼容历史明文）
        'api_key': decrypt_secret(provider.get('api_key', '')),
        'base_url': provider.get('base_url', ''),
        'model': provider.get('model', ''),
    }


def get_all_config():
    """获取完整配置（用于前端展示，API Key 会被脱敏）"""
    config = _load_config()
    providers_cfg = config.get('providers', {}) or {}
    active = config.get('active_provider') or ''
    if active not in providers_cfg:
        active = ''
    result = {
        'active_provider': active,
        'providers': {},
        'updated_at': config.get('updated_at', ''),
    }
    for key, p in config.get('providers', {}).items():
        result['providers'][key] = {
            'name': p.get('name', ''),
            'api_key': _mask_key(decrypt_secret(p.get('api_key', ''))),
            'base_url': p.get('base_url', ''),
            'model': p.get('model', ''),
            'enabled': p.get('enabled', True),
            'description': p.get('description', ''),
            'has_key': bool(p.get('api_key', '')),
        }
    return result


def _normalize_base_url(base_url):
    """校验并规范化 AI 服务地址

    安全考虑：base_url 决定后端会把 api_key 发到哪里。
    - 必须是 http/https；非本机地址必须用 https（避免密钥明文过网）
    - 拒绝带用户信息/片段的地址，避免构造歧义
    """
    from urllib.parse import urlparse

    value = (base_url or '').strip()
    if not value:
        return ''
    parsed = urlparse(value)
    if parsed.scheme not in ('http', 'https'):
        raise ValueError('Base URL 只支持 http/https 协议')
    if not parsed.hostname:
        raise ValueError('Base URL 缺少主机名')
    if parsed.username or parsed.password:
        raise ValueError('Base URL 不允许包含用户名/密码')
    if parsed.fragment:
        raise ValueError('Base URL 不允许包含 # 片段')
    host = parsed.hostname.lower()
    is_local = host in ('localhost', '127.0.0.1', '::1')
    if parsed.scheme == 'http' and not is_local:
        raise ValueError('Base URL 必须使用 https（本机地址除外）')
    return value.rstrip('/')


def update_provider(provider_key, data):
    """更新单个提供商配置

    Args:
        provider_key: 提供商标识 (deepseek/qwen/openai/custom)
        data: { api_key, base_url, model, enabled, name, description }
    """
    config = _load_config()
    providers = config.setdefault('providers', {})

    if provider_key not in providers:
        # 新增提供商（自定义或由预设模板创建）
        providers[provider_key] = {
            'name': data.get('name', provider_key),
            'api_key': '',
            'base_url': '',
            'model': '',
            'enabled': True,
            'description': data.get('description', ''),
        }
        # 首个添加的模型自动设为当前激活，省去再点一次「设为默认」
        if not config.get('active_provider'):
            config['active_provider'] = provider_key

    provider = providers[provider_key]

    # 更新字段（空 API Key 表示不修改）
    if 'name' in data:
        provider['name'] = data['name']
    new_key = data.get('api_key', '')
    needs_new_key = bool(new_key) and new_key != '********'

    if 'base_url' in data:
        new_base_url = _normalize_base_url(data['base_url'])
        # 防「改地址偷密钥」：已存有 Key 的情况下修改 Base URL，必须同时重新填写 Key
        if (provider.get('api_key') and not needs_new_key
                and new_base_url != (provider.get('base_url') or '').rstrip('/')):
            raise ValueError('修改 Base URL 时必须同时重新填写 API Key')
        provider['base_url'] = new_base_url
    if 'model' in data:
        provider['model'] = data['model'].strip()
    if 'enabled' in data:
        provider['enabled'] = bool(data['enabled'])
    if 'description' in data:
        provider['description'] = data['description']
    # API Key 单独处理：传入空字符串表示不修改，传入非空表示更新
    # 写盘前加密，避免数据库里出现明文 Key
    if needs_new_key:
        provider['api_key'] = encrypt_secret(new_key.strip())

    _save_config(config)
    return provider_key


def set_active_provider(provider_key):
    """设置当前激活的提供商"""
    config = _load_config()
    if provider_key not in config.get('providers', {}):
        raise ValueError(f'提供商 {provider_key} 不存在')
    config['active_provider'] = provider_key
    _save_config(config)
    return provider_key


def delete_provider(provider_key):
    """删除提供商

    预设已改为模板，不再自动安装，因此不存在「内置不可删」的概念，
    页面上添加的提供商都可以删除。
    """
    config = _load_config()
    providers = config.get('providers', {}) or {}
    if provider_key not in providers:
        raise ValueError(f'提供商 {provider_key} 不存在')
    providers.pop(provider_key, None)
    if config.get('active_provider') == provider_key:
        config['active_provider'] = next(iter(providers), '')
    _save_config(config)
    return provider_key


def _mask_key(key):
    """API Key 脱敏处理"""
    if not key:
        return ''
    if len(key) <= 8:
        return '*' * len(key)
    return key[:4] + '****' + key[-4:]


def test_provider_connection(provider_key, api_key=None, base_url=None, model=None):
    """测试 AI 提供商连接

    Args:
        provider_key: 提供商标识
        api_key: 传入则使用，否则用已保存的
        base_url: 同上
        model: 同上

    Returns:
        dict: { success, message, latency_ms }
    """
    import urllib.request
    import urllib.error
    import time

    # 获取配置
    if api_key and base_url and model:
        # 直接使用传入的临时配置测试
        use_key = api_key
        use_url = base_url.rstrip('/')
        use_model = model
    else:
        config = _load_config()
        provider = config.get('providers', {}).get(provider_key, {})
        use_key = api_key or decrypt_secret(provider.get('api_key', ''))
        use_url = (base_url or provider.get('base_url', '')).rstrip('/')
        use_model = model or provider.get('model', '')

    if not use_key:
        return {'success': False, 'message': 'API Key 未配置', 'latency_ms': 0}
    if not use_url:
        return {'success': False, 'message': 'Base URL 未配置', 'latency_ms': 0}
    if not use_model:
        return {'success': False, 'message': '模型名称未配置', 'latency_ms': 0}

    # 调用 /chat/completions 接口发送一个简单的测试消息
    url = f'{use_url}/chat/completions'
    payload = {
        'model': use_model,
        'messages': [{'role': 'user', 'content': '回复"ok"两个字'}],
        'max_tokens': 10,
        'temperature': 0,
    }

    req = urllib.request.Request(url, data=json.dumps(payload).encode('utf-8'))
    req.add_header('Content-Type', 'application/json')
    req.add_header('Authorization', f'Bearer {use_key}')

    start_time = time.time()
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            result = json.loads(resp.read().decode('utf-8'))
            latency = int((time.time() - start_time) * 1000)
            # 提取返回内容
            content = result.get('choices', [{}])[0].get('message', {}).get('content', '')
            return {
                'success': True,
                'message': f'连接成功，模型返回: "{content[:50]}"',
                'latency_ms': latency,
                'model': result.get('model', use_model),
            }
    except urllib.error.HTTPError as e:
        latency = int((time.time() - start_time) * 1000)
        error_body = ''
        try:
            error_body = e.read().decode('utf-8', errors='replace')[:300]
        except Exception:
            pass
        return {
            'success': False,
            'message': f'HTTP {e.code}: {error_body or e.reason}',
            'latency_ms': latency,
        }
    except urllib.error.URLError as e:
        latency = int((time.time() - start_time) * 1000)
        return {
            'success': False,
            'message': f'连接失败: {str(e.reason)}',
            'latency_ms': latency,
        }
    except Exception as e:
        latency = int((time.time() - start_time) * 1000)
        return {
            'success': False,
            'message': f'测试失败: {str(e)}',
            'latency_ms': latency,
        }
