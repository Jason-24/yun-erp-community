"""
图片存储配置 API 路由

提供可视化配置图片存储（替代手工编辑 .env）：
- GET  /api/config/storage          读取当前存储配置（密钥脱敏）
- PUT  /api/config/storage          保存存储配置（持久化到 storage_config 表）- POST /api/config/storage/test     测试存储配置（七牛 / 腾讯云实传验证，本地域名校验）
- GET  /api/config/storage/usage    查询本地图片占用与当前配置的发布可用性
"""
from flask import Blueprint, request

from services.storage_service import (
    _get_storage_config,
    save_storage_config,
    test_connection,
    get_storage_usage,
    normalize_storage_type,
    tencent_missing_fields,
    SECRET_FIELDS,
)
from utils.response import success_response, error_response, handle_errors

storage_config_bp = Blueprint('storage_config', __name__)

# 前端字段（驼峰） → 表字段（下划线）
_FIELD_MAP = {
    'storageType': 'storage_type',
    'imageBaseUrl': 'image_base_url',
    'qiniuAccessKey': 'qiniu_access_key',
    'qiniuSecretKey': 'qiniu_secret_key',
    'qiniuBucket': 'qiniu_bucket',
    'qiniuDomain': 'qiniu_domain',
    'tencentSecretId': 'tencent_secret_id',
    'tencentSecretKey': 'tencent_secret_key',
    'tencentBucket': 'tencent_bucket',
    'tencentRegion': 'tencent_region',
    'tencentEndpoint': 'tencent_endpoint',
    'tencentDomain': 'tencent_domain',
    'autoCompress': 'auto_compress',
    'compressMaxEdge': 'compress_max_edge',
    'compressQuality': 'compress_quality',
}


def _mask_secret(value):
    """密钥脱敏：只保留前 4 位和后 4 位"""
    if not value:
        return ''
    if len(value) <= 8:
        return '****'
    return f'{value[:4]}****{value[-4:]}'


def _to_frontend(cfg, mask=True):
    """把后端配置转成前端驼峰结构；mask=True 时脱敏密钥"""
    return {
        'storageType': cfg['storage_type'],
        'imageBaseUrl': cfg['image_base_url'],
        'qiniuAccessKey': _mask_secret(cfg['qiniu_access_key']) if mask else cfg['qiniu_access_key'],
        'qiniuSecretKey': _mask_secret(cfg['qiniu_secret_key']) if mask else cfg['qiniu_secret_key'],
        'qiniuBucket': cfg['qiniu_bucket'],
        'qiniuDomain': cfg['qiniu_domain'],
        'tencentSecretId': _mask_secret(cfg['tencent_secret_id']) if mask else cfg['tencent_secret_id'],
        'tencentSecretKey': _mask_secret(cfg['tencent_secret_key']) if mask else cfg['tencent_secret_key'],
        'tencentBucket': cfg['tencent_bucket'],
        'tencentRegion': cfg['tencent_region'],
        'tencentEndpoint': cfg['tencent_endpoint'],
        'tencentDomain': cfg['tencent_domain'],
        'autoCompress': cfg['auto_compress'],
        'compressMaxEdge': cfg['compress_max_edge'],
        'compressQuality': cfg['compress_quality'],
        # 是否已从 .env 读到值（前端用来提示"来自环境变量"）
        'hasAccessKey': bool(cfg['qiniu_access_key']),
        'hasSecretKey': bool(cfg['qiniu_secret_key']),
        'hasTencentSecretId': bool(cfg['tencent_secret_id']),
        'hasTencentSecretKey': bool(cfg['tencent_secret_key']),
    }


@storage_config_bp.route('/config/storage', methods=['GET'])
@handle_errors
def get_storage_config_route():
    """读取图片存储配置（密钥已脱敏）"""
    cfg = _get_storage_config()
    return success_response(data=_to_frontend(cfg))


@storage_config_bp.route('/config/storage', methods=['PUT'])
@handle_errors
def update_storage_config_route():
    """保存图片存储配置

    请求体（驼峰）：
    {
        "storageType": "tencent",           // local / qiniu / tencent（cos 等别名会归一化）
        "imageBaseUrl": "https://img.xxx.com",
        "qiniuAccessKey": "...",
        "qiniuSecretKey": "...",
        "qiniuBucket": "...",
        "qiniuDomain": "https://cdn.xxx.com",
        "tencentSecretId": "...",
        "tencentSecretKey": "...",
        "tencentBucket": "...",
        "tencentRegion": "ap-guangzhou",
        "tencentEndpoint": "https://xxx.cos.ap-guangzhou.myqcloud.com",
        "tencentDomain": "https://img.xxx.com",
        "autoCompress": true,
        "compressMaxEdge": 1600,
        "compressQuality": 85
    }

    说明：密钥字段若传入脱敏值（含 ****）则忽略，避免把掩码写回数据库。
    """
    data = request.get_json()
    if not data:
        return error_response('请求体不能为空')

    updates = {}
    for camel, snake in _FIELD_MAP.items():
        if camel not in data:
            continue
        value = data[camel]

        # 密钥字段：忽略脱敏回显值
        if snake in SECRET_FIELDS:
            if isinstance(value, str) and '****' in value:
                continue
            updates[snake] = (value or '').strip()
            continue

        if snake == 'storage_type':
            normalized = normalize_storage_type(value or 'local')
            if not normalized:
                return error_response('存储类型只能是 local、qiniu 或 tencent')
            updates[snake] = normalized
            continue

        if snake == 'auto_compress':
            updates[snake] = 1 if value else 0
            continue

        if snake in ('compress_max_edge', 'compress_quality'):
            try:
                num = int(value)
            except (TypeError, ValueError):
                return error_response(f'{camel} 必须是整数')
            if snake == 'compress_max_edge' and not (200 <= num <= 8000):
                return error_response('压缩最长边需在 200-8000 之间')
            if snake == 'compress_quality' and not (1 <= num <= 100):
                return error_response('压缩质量需在 1-100 之间')
            updates[snake] = num
            continue

        # 文本字段：去空格、域名去尾部斜杠
        text = (value or '').strip()
        if snake in ('image_base_url', 'qiniu_domain', 'tencent_domain', 'tencent_endpoint'):
            text = text.rstrip('/')
        updates[snake] = text

    if not updates:
        return error_response('无有效更新字段')

    save_storage_config(updates)
    return success_response(data=_to_frontend(_get_storage_config()), msg='存储配置已保存')


@storage_config_bp.route('/config/storage/test', methods=['POST'])
@handle_errors
def test_storage_config_route():
    """测试存储连接

    支持两种用法：
    1. 不传请求体：测试已保存的配置
    2. 传请求体：测试未保存的表单值（便于先验证再保存）
    """
    data = request.get_json(silent=True) or {}

    if data:
        # 合并：未传的字段沿用已保存配置；脱敏的密钥沿用库里的真实值
        cfg = _get_storage_config()
        for camel, snake in _FIELD_MAP.items():
            if camel not in data:
                continue
            value = data[camel]
            if snake in SECRET_FIELDS:
                if isinstance(value, str) and '****' in value:
                    continue
                cfg[snake] = (value or '').strip()
            elif snake == 'storage_type':
                cfg[snake] = normalize_storage_type(value) or 'local'
            elif snake == 'auto_compress':
                cfg[snake] = bool(value)
            elif snake in ('compress_max_edge', 'compress_quality'):
                try:
                    cfg[snake] = int(value)
                except (TypeError, ValueError):
                    pass
            elif snake in ('image_base_url', 'qiniu_domain', 'tencent_domain', 'tencent_endpoint'):
                cfg[snake] = (value or '').strip().rstrip('/')
            else:
                cfg[snake] = (value or '').strip()
    else:
        cfg = _get_storage_config()

    result = test_connection(cfg)
    return success_response(data=result, msg=result.get('message', ''))


@storage_config_bp.route('/config/storage/usage', methods=['GET'])
@handle_errors
def get_storage_usage_route():
    """查询本地图片占用，并给出当前配置的「发布可用性」判断

    publishReady=False 表示当前配置下发布到 Ozon 会因图片不可访问而失败。
    """
    cfg = _get_storage_config()
    usage = get_storage_usage()

    warnings = []
    publish_ready = True

    if cfg['storage_type'] == 'qiniu':
        missing = [
            label for key, label in (
                ('qiniu_access_key', 'AccessKey'),
                ('qiniu_secret_key', 'SecretKey'),
                ('qiniu_bucket', 'Bucket'),
                ('qiniu_domain', '访问域名'),
            ) if not cfg[key]
        ]
        if missing:
            publish_ready = False
            warnings.append(f'七牛云配置不完整，缺少：{"、".join(missing)}')
    elif cfg['storage_type'] == 'tencent':
        missing = tencent_missing_fields(cfg)
        if missing:
            publish_ready = False
            warnings.append(f'腾讯云配置不完整，缺少：{"、".join(missing)}')
    else:
        base = cfg['image_base_url']
        if not base:
            publish_ready = False
            warnings.append('本地存储未配置公网访问域名，发布时生成的 localhost 地址 Ozon 无法访问')
        elif 'localhost' in base or '127.0.0.1' in base:
            publish_ready = False
            warnings.append(f'图片域名 {base} 是内网地址，Ozon 服务器无法访问')
        elif not base.startswith('https://'):
            warnings.append(f'图片域名 {base} 未使用 HTTPS，部分 Ozon 类目可能拒绝')

    return success_response(data={
        **usage,
        'storageType': cfg['storage_type'],
        'publishReady': publish_ready,
        'warnings': warnings,
    })
