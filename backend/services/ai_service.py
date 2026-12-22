"""
AI 服务模块
封装 AI 内容生成能力（标题优化、描述生成、关键词推荐、多语言翻译等）
使用真实 AI 提供商（通过 ai_config_service 配置）。未配置或调用失败时直接报错。
"""
import json
import urllib.request
import urllib.error


class AIService:
    """AI 内容生成服务

    调用通过 ai_config_service 配置的大模型 API（DeepSeek/通义千问/OpenAI 等）。
    """

    @classmethod
    def generate(cls, content_type, text, params=None, *, config=None):
        """生成 AI 内容

        :param content_type: 生成类型 title/description/keywords/translate
        :param text: 输入文本
        :param params: 额外参数（platform, language 等）
        :return: 生成的文本内容
        """
        params = params or {}
        result = cls._call_ai(content_type, text, params, config)
        if not result:
            raise RuntimeError('AI 未返回有效内容')
        return result

    @classmethod
    def _call_ai(cls, content_type, text, params, config):
        """调用真实 AI 提供商的 API

        使用 ai_config_service 获取配置，通过 OpenAI 兼容接口调用。
        未配置 API Key 或模型时直接报错。
        """
        from services.ai_config_service import get_ai_config

        if config is None:
            config = get_ai_config()
        if not config.get('api_key'):
            raise RuntimeError('AI API Key 未配置')

        api_key = config['api_key']
        base_url = config.get('base_url', '').rstrip('/')
        model = config.get('model', '')

        if not base_url or not model:
            raise RuntimeError('AI base_url 或 model 未配置')

        from services.ai_prompt_service import render_prompt
        system_prompt, user_prompt = render_prompt(content_type, text, params)

        # 调用 OpenAI 兼容接口
        url = f'{base_url}/chat/completions'
        payload = {
            'model': model,
            'messages': [
                {'role': 'system', 'content': system_prompt},
                {'role': 'user', 'content': user_prompt},
            ],
            'max_tokens': 2000,
            'temperature': 0.2 if content_type == 'translate' else 0.5,
        }

        req = urllib.request.Request(url, data=json.dumps(payload).encode('utf-8'))
        req.add_header('Content-Type', 'application/json')
        req.add_header('Authorization', f'Bearer {api_key}')

        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                result = json.loads(resp.read().decode('utf-8'))
                choices = result.get('choices') if isinstance(result, dict) else None
                if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                    return None
                choice = choices[0]
                if choice.get('finish_reason') == 'length':
                    raise RuntimeError('AI 输出被截断，请缩短输入后重试')
                message = choice.get('message')
                content = message.get('content') if isinstance(message, dict) else None
                return content.strip() if isinstance(content, str) else None
        except urllib.error.HTTPError as exc:
            from services.ai_config_service import provider_http_error
            raise RuntimeError(provider_http_error(exc.code)) from exc
        except OSError as exc:
            raise RuntimeError('AI 服务连接失败或超时，请稍后重试') from exc
        except ValueError as exc:
            raise RuntimeError('AI 服务返回了无法解析的响应') from exc
