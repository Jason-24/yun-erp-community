"""
AI 模型管理 API 路由
提供 AI 提供商配置的 CRUD、激活切换、连接测试等接口
整个系统共用一份配置，由 ai_config_service 统一管理持久化
"""
from flask import Blueprint, request
from utils.response import success_response, error_response, handle_errors
from services import ai_config_service

model_bp = Blueprint('model', __name__)


@model_bp.route('/ai/models', methods=['GET'])
@handle_errors
def get_models():
    """获取所有 AI 模型配置

    返回当前激活的提供商、所有提供商列表（API Key 脱敏）和最后更新时间
    """
    config = ai_config_service.get_all_config()
    return success_response(data=config, msg='获取配置成功')


@model_bp.route('/ai/models/presets', methods=['GET'])
@handle_errors
def get_model_presets():
    """获取内置模型模板列表

    仅作为「添加模型」弹窗的快捷填充选项，不会自动写入配置。
    返回: [{ key, name, base_url, model, description, enabled }, ...]
    """
    return success_response(
        data=ai_config_service.list_preset_templates(),
        msg='获取模板成功',
    )


@model_bp.route('/ai/models/<provider_key>', methods=['PUT'])
@handle_errors
def update_model(provider_key):
    """更新单个 AI 提供商配置

    请求体: {
        "api_key": "sk-xxx",       // 空 or ******** 表示不修改
        "base_url": "https://...",  // 可选
        "model": "deepseek-chat",   // 可选
        "enabled": true,            // 可选
        "name": "DeepSeek",         // 可选，仅自定义生效
        "description": "..."        // 可选
    }
    """
    body = request.get_json(silent=True) or {}
    ai_config_service.update_provider(provider_key, body)
    return success_response(msg='配置已保存')


@model_bp.route('/ai/models/active', methods=['PUT'])
@handle_errors
def set_active_model():
    """设置当前激活的 AI 提供商

    请求体: { "provider": "deepseek" }
    """
    body = request.get_json(silent=True) or {}
    provider_key = body.get('provider', '').strip()
    if not provider_key:
        return error_response(msg='缺少 provider 参数', code=400)
    try:
        ai_config_service.set_active_provider(provider_key)
        return success_response(msg=f'已切换至 {provider_key}')
    except ValueError as e:
        return error_response(msg=str(e), code=400)


@model_bp.route('/ai/models/<provider_key>', methods=['DELETE'])
@handle_errors
def delete_model(provider_key):
    """删除 AI 提供商（页面上添加的都可删）"""
    try:
        ai_config_service.delete_provider(provider_key)
        return success_response(msg=f'已删除提供商 {provider_key}')
    except ValueError as e:
        return error_response(msg=str(e), code=400)


@model_bp.route('/ai/models/test', methods=['POST'])
@handle_errors
def test_model_connection():
    """测试 AI 提供商连接

    请求体: {
        "provider": "deepseek",
        // 可选：传入则测试临时配置，否则用已保存的配置
        "api_key": "sk-xxx",
        "base_url": "https://...",
        "model": "..."
    }
    """
    body = request.get_json(silent=True) or {}
    provider_key = body.get('provider', '').strip()
    api_key = body.get('api_key', '').strip()
    base_url = body.get('base_url', '').strip()
    model = body.get('model', '').strip()

    if not provider_key and not (api_key and base_url and model):
        return error_response(msg='缺少 provider 参数', code=400)
    result = ai_config_service.test_provider_connection(
        provider_key, api_key=api_key, base_url=base_url, model=model
    )

    if result.get('success'):
        return success_response(data=result, msg=result.get('message', '连接成功'))
    return error_response(msg=result.get('message', '连接失败'), code=400, data=result)


@model_bp.route('/ai/models/status', methods=['GET'])
@handle_errors
def get_models_status():
    """获取当前激活的 AI 提供商配置状态（轻量接口，供其他模块检查）

    返回: { "provider": "deepseek", "name": "DeepSeek", "has_key": true, "model": "deepseek-chat" }
    不返回完整 API Key，只返回是否已配置
    """
    config = ai_config_service.get_ai_config()
    return success_response(data={
        'provider': config.get('provider', ''),
        'name': config.get('name', ''),
        'model': config.get('model', ''),
        'has_key': bool(config.get('api_key', '')),
        'base_url': config.get('base_url', ''),
    })


@model_bp.route('/ai/generate-description', methods=['POST'])
@handle_errors
def generate_description():
    """AI 生成商品描述（C5）

    复用 AIService.generate('description', ...)，自动使用当前激活的 AI 提供商。
    未配置 API Key 或调用失败时返回错误。

    请求体:
      {
        "title": "商品标题",            # 必填，作为生成主输入
        "sourceDescription": "源描述",  # 可选，作为参考文本
        "platform": "ozon",            # 可选，默认 ozon
        "language": "ru"               # 可选，默认 ru（俄语）；可选 en/de/zh
      }

    返回:
      {
        "content": "生成的描述文本",
        "provider": "qwen",            # 实际使用的提供商 key
        "model": "qwen-plus",
        "language": "ru"
      }
    """
    body = request.get_json(silent=True) or {}
    title = (body.get('title') or '').strip()
    if not title:
        return error_response(msg='商品标题不能为空', code=400)

    source_desc = (body.get('sourceDescription') or '').strip()
    platform = body.get('platform') or 'ozon'
    language = body.get('language') or 'ru'

    # 拼接输入文本：标题 + 源描述（如有，截断防止 token 超限）
    text = title
    if source_desc:
        text = f'{title}\n\n[源商品描述参考]\n{source_desc[:1500]}'

    from services.ai_service import AIService

    config = ai_config_service.get_ai_config()

    try:
        content = AIService.generate('description', text, {
            'platform': platform,
            'language': language,
        }, config=config)
    except RuntimeError as exc:
        return error_response(msg=str(exc), code=502)

    return success_response(data={
        'content': content,
        'provider': config.get('provider', ''),
        'model': config.get('model', ''),
        'language': language,
    }, msg='描述生成成功')

@model_bp.route('/ai/generate', methods=['POST'])
@handle_errors
def generate_ai_content():
    """AI 内容生成（采集箱 / 商品编辑页的「AI生成」按钮调用）

    请求体:
      {
        "contentType": "title",       # title / description / keywords / translate / custom
        "text": "商品原始标题或描述",   # 生成依据
        "prompt": "自定义提示词",       # contentType=custom 时使用
        "platform": "ozon",           # 可选，默认 ozon
        "language": "ru"              # 可选，默认 ru
      }

    返回:
      { "text": "...", "content": "...", "provider": "deepseek", "model": "deepseek-chat" }
    """
    from services.ai_prompt_service import CONTENT_TYPES

    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict) or any(
        not isinstance(body.get(k, ''), str)
        for k in ('type', 'contentType', 'prompt', 'text', 'language', 'platform')
    ):
        return error_response('AI 请求参数格式不正确', 400)
    content_type = (body.get('contentType') or body.get('type') or 'custom').strip()
    if content_type not in CONTENT_TYPES:
        return error_response('不支持的 AI 生成类型', 400)
    text = body.get('text', '').strip()
    prompt = body.get('prompt', '').strip()
    platform = body.get('platform', '').strip() or 'ozon'
    language = body.get('language', '').strip() or 'ru'

    if content_type == 'custom':
        if not prompt:
            return error_response('请输入自定义指令', 400)
        text = f'{prompt}\n\n[商品资料]\n{text}' if text else prompt
    if not text:
        return error_response('请先输入商品信息或待处理文本', 400)

    config = ai_config_service.get_ai_config()
    if not config.get('api_key') or not config.get('model') or not config.get('base_url'):
        return error_response('请管理员先在 AI 模型配置中设置文案模型和密钥', 400)

    from services.ai_service import AIService

    try:
        content = AIService.generate(content_type, text, {
            'platform': platform,
            'language': language,
        }, config=config)
    except RuntimeError as exc:
        return error_response(msg=str(exc), code=502)

    return success_response(data={
        'text': content,
        'content': content,
        'provider': config.get('provider', ''),
        'model': config.get('model', ''),
        'language': language,
    }, msg='AI 生成成功')


# ===== AI 提示词可视化配置 =====

@model_bp.route('/ai/prompts', methods=['GET'])
@handle_errors
def get_ai_prompts():
    """获取所有 AI 提示词配置

    缺失或未改过的类型返回内置默认模板（isDefault=true）。
    """
    from services import ai_prompt_service
    return success_response(data={
        'prompts': ai_prompt_service.get_prompts(),
        'placeholders': ai_prompt_service.PLACEHOLDERS,
        'contentTypes': ai_prompt_service.CONTENT_TYPES,
    })


@model_bp.route('/ai/prompts', methods=['PUT'])
@handle_errors
def update_ai_prompts():
    """保存 AI 提示词配置

    请求体：
    {
        "prompts": {
            "title": { "system": "...", "user": "...", "enabled": true },
            "description": { ... }
        }
    }

    校验：system/user 不能为空；user 必须包含 {text} 占位符。
    """
    from services import ai_prompt_service

    body = request.get_json(silent=True) or {}
    prompts = body.get('prompts')
    if not isinstance(prompts, dict) or not prompts:
        return error_response(msg='prompts 不能为空', code=400)

    try:
        result = ai_prompt_service.update_prompts(prompts)
    except ValueError as e:
        return error_response(msg=str(e), code=400)

    return success_response(data={'prompts': result}, msg=f'已保存 {len(prompts)} 项提示词')


@model_bp.route('/ai/prompts/reset', methods=['POST'])
@handle_errors
def reset_ai_prompts():
    """重置提示词为内置默认值

    请求体可选：{ "contentTypes": ["title", "description"] }，不传则重置全部。
    """
    from services import ai_prompt_service

    body = request.get_json(silent=True) if request.data else {}
    if not isinstance(body, dict):
        return error_response('提示词格式不正确', 400)
    content_types = body.get('contentTypes')
    if body and (not isinstance(content_types, list) or not content_types
                 or not all(isinstance(key, str) for key in content_types)):
        return error_response('提示词格式不正确', 400)

    try:
        result = ai_prompt_service.reset_prompts(content_types)
    except ValueError as e:
        return error_response(msg=str(e), code=400)

    return success_response(data={'prompts': result}, msg='已重置为默认提示词')


@model_bp.route('/ai/prompts/preview', methods=['POST'])
@handle_errors
def preview_ai_prompt():
    """预览提示词渲染结果（不调用 AI，仅替换占位符）

    请求体：
    {
        "contentType": "title",
        "system": "...",      // 可选，不传则用已保存的
        "user": "...",        // 可选
        "sampleText": "商品信息示例",
        "platform": "ozon",
        "language": "ru"
    }
    """
    from services import ai_prompt_service

    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return error_response('提示词格式不正确', 400)
    content_type = body.get('contentType') or 'title'
    if not isinstance(content_type, str) or content_type not in ai_prompt_service.CONTENT_TYPES:
        return error_response('不支持的 AI 生成类型', 400)

    sample_text = body.get('sampleText') or '（这里显示用户输入的商品内容）'
    params = {
        'platform': body.get('platform') or 'ozon',
        'language': body.get('language') or 'ru',
    }

    template = ai_prompt_service.get_prompts()[content_type]
    for field in ('system', 'user', 'enabled'):
        if field in body:
            template[field] = body[field]
    if not all(isinstance(value, str) for value in (
        template['system'], template['user'], sample_text, params['language'], params['platform']
    )) or not isinstance(template['enabled'], bool):
        return error_response('提示词格式不正确', 400)
    system, user = ai_prompt_service.render_prompt(content_type, sample_text, params, template)
    return success_response(data={'system': system, 'user': user})
