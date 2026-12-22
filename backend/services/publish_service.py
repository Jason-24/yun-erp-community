# Modified by Yun-ERP maintainers. Rebuilt from the readable source at 3611402.
"""
发布服务模块
处理商品发布到 Ozon 平台的业务逻辑
"""
import os
import threading
import time
import urllib.parse
import json
import copy
import hashlib
import re
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from models.product import PublishTask, Product, PublishRecord
from db import get_connection
from utils.store_scope import business_filter
from models.business_store import write_record
from services.ozon_api import (
    import_products, get_import_info, get_attribute_values_full,
    update_prices, update_stocks, OzonAPIError, api_request_budget,
)
from services.platform_sku_service import ensure_platform_sku_codes
from services.price_policy import apply_automatic_old_prices
from services.content_fields import annotation_text, rich_document
from utils import net_guard

# 发布任务后台线程池（并发数可通过环境变量 OZON_PUBLISH_WORKERS 配置，默认 3）
from services.publish.images import (
    _apply_authoritative_single_sku_images, preprocess_images_for_publish,
)
from services.publish.attributes import (
    _ATTR_NAME_SYNONYMS, _ATTR_VALUE_SYNONYMS, _match_attr_name, _match_dict_value,
    _match_large_dictionary_values, _normalize_product_category_ids,
    _get_bilingual_category_attributes, match_attributes_by_name, build_ozon_attributes,
    _dictionary_attribute_schema, _resolve_dictionary_value_ids,
    repair_dictionary_attribute_values, BRAND_KEYWORDS, _is_no_brand_value,
    prefill_required_attributes,
)
from services.publish.payload import (
    validate_ozon_product_items, _get_store_currency, _first_positive_number,
    _normalize_dimension_mm, _resolve_item_weight, _resolve_item_dimensions,
    _MODEL_ATTR_KEYWORDS, _inject_merge_code_to_model_attr, _inject_product_video_attributes,
    build_ozon_product_item, _sku_offer_id, _valid_skus, _normalize_publish_mode,
    _has_merge_model_id, _should_split_sku_items, _product_for_single_sku, _sku_publish_gallery,
    _merge_source_attrs_to_item, build_ozon_product_items,
)
from services.publish.sku import (
    COLOR_NAME_KEYWORDS, _normalize_color_name_for_ozon, _normalize_dictionary_color_label,
    _split_dictionary_color_values, _color_lookup_candidates, promote_collected_sku_combos,
    clean_legacy_flattened_sku_aspects, promote_product_color_to_skus,
    normalize_collected_color_skus, _is_color_name_attr, _sku_attr_id, _sku_attr_dictionary_id,
    _match_sku_category_attr, _resolve_sku_attr_defs, _ensure_color_name_in_sku_combos,
    build_ozon_skus, _match_color_in_dictionary, _find_color_id,
)
from services.publish.rich_content import (
    RICH_CONTENT_ATTRIBUTE_ID, ANNOTATION_ATTRIBUTE_ID, RICH_CONTENT_ATTRIBUTE_IDS,
    ANNOTATION_MAX_LENGTH, RICH_CONTENT_VERSION, RICH_ALLOWED_WIDGETS, _push_item_warning,
    _RICH_TEXT_SKIP_KEYS, _rich_content_visible_text, _CYRILLIC_LETTER_RE, _LATIN_LETTER_RE,
    _CJK_RE, _HTML_TAG_RE, _URL_RE, describe_annotation_problems, _normalize_rich_version,
    normalize_rich_content_json, normalize_rich_content_attribute_values,
)
from services.publish.post_publish import (
    _stock_task_locks, _publish_stock_snapshot, sync_publish_inventory, _local_sku_stock_items,
    push_stock_for_published_product, _build_price_stock_items, update_published_product,
)

_executor = ThreadPoolExecutor(
    max_workers=int(os.environ.get('OZON_PUBLISH_WORKERS', '3')),
    thread_name_prefix='publish'
)

# 图片下载并发线程池（独立于发布线程池，避免图片下载占用发布通道）
_image_executor = ThreadPoolExecutor(
    max_workers=int(os.environ.get('OZON_IMAGE_WORKERS', '5')),
    thread_name_prefix='img-dl'
)

class _TokenBucket:
    """令牌桶限流器（线程安全）

    用于限制 Ozon API 调用速率，避免批量发布时触发 429 速率限制。
    令牌按固定速率补充，调用前必须 acquire 一个令牌；桶容量允许有限突发。

    通过环境变量配置：
      OZON_API_RPS   - 每秒补充的令牌数（默认 1，即每秒 1 个 API 请求）
      OZON_API_BURST - 桶容量（突发上限，默认 3）
    """

    def __init__(self, rate, burst):
        self.rate = float(rate)
        self.capacity = float(burst)
        self.tokens = float(burst)
        self.last_refill = time.monotonic()
        self._cond = threading.Condition(threading.Lock())

    def acquire(self, timeout=60):
        """获取一个令牌；超时则强制返回（避免无限阻塞业务流程）"""
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                now = time.monotonic()
                elapsed = now - self.last_refill
                self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
                self.last_refill = now

                if self.tokens >= 1.0:
                    self.tokens -= 1.0
                    self._cond.notify_all()
                    return True

                # 计算还需等待多久才能攒到 1 个令牌
                wait = (1.0 - self.tokens) / self.rate if self.rate > 0 else 1.0
                remaining = deadline - now
                if wait >= remaining:
                    # 超时：强制放行（避免限流器卡死业务），扣至 0
                    self.tokens = 0.0
                    self._cond.notify_all()
                    return False

                # 释放锁并等待，期间其他线程可以 acquire
                self._cond.wait(timeout=wait)

# Ozon API 调用限流器（保护 import_products 等接口的调用速率）
_ozon_rate_limiter = _TokenBucket(
    rate=float(os.environ.get('OZON_API_RPS', '1')),
    burst=float(os.environ.get('OZON_API_BURST', '3')),
)

OZON_IMPORT_SUCCESS_STATUSES = {
    'imported',
}

OZON_IMPORT_PROCESSING_STATUSES = {
    'pending', 'processing', 'validation',
}

OZON_IMPORT_FAILED_STATUSES = {
    'failed', 'rejected', 'not_processed',
}

# 发布成功后仍要向 Ozon 复核的时间窗口（秒）：审核结论（含
# DESCRIPTION_DECLINE 之类）通常在发布后几分钟到几小时才出。
RECENT_PUBLISHED_VERIFY_SECONDS = 48 * 3600

# 同一任务两次复核之间的最小间隔（秒），避免刷 Ozon 接口
RECENT_VERIFY_INTERVAL_SECONDS = 10 * 60

RECENT_VERIFY_BATCH_SIZE = 10

_recent_verify_at = {}

_recent_verify_lock = threading.Lock()

def _parse_iso_timestamp(value):
    """把 ISO 时间串（含结尾 Z / 时区偏移）转成时间戳；无法解析返回 None"""
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        from datetime import datetime, timezone
        if text.endswith('Z'):
            text = text[:-1] + '+00:00'
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (TypeError, ValueError):
        return None

def _recent_verify_failures(task):
    try:
        return max(0, int(task.get('backgroundVerifyFailures') or 0))
    except (TypeError, ValueError, OverflowError):
        return 0

def _recent_verify_interval(task, now):
    failures = _recent_verify_failures(task)
    if failures:
        return min(5 * 60 * 2 ** min(failures - 1, 4), 60 * 60)
    created = _parse_iso_timestamp(task.get('createdAt')) or now
    age = max(0, now - created)
    if age < 2 * 3600:
        return RECENT_VERIFY_INTERVAL_SECONDS
    if age < 24 * 3600:
        return 30 * 60
    return 60 * 60

def _recent_verify_last_checked(task):
    # check_status persists this timestamp, including failed and manual queries.
    # The small in-memory reservation also covers a query still in flight.
    return max(_recent_verify_at.get(task.get('id'), 0),
               _parse_iso_timestamp(task.get('lastCheckedAt')) or 0)

def _publish_verification_state(task):
    """Ignore timestamps and wording; log meaningful status/SKU/error changes."""
    return {'status': task.get('status'), 'error': task.get('error') or None,
            **{key: task.get(key) or [] for key in ('errors', 'platformStatuses', 'skuProgress')}}

def _format_ozon_errors(errors):
    details = []
    for err in errors or []:
        if not isinstance(err, dict):
            details.append(str(err))
            continue
        attr_name = err.get('attribute_name') or err.get('field') or err.get('attribute_id') or ''
        msg = (
            err.get('message')
            or err.get('description')
            or err.get('detail')
            or err.get('code')
            or str(err)
        )
        details.append(f'[{attr_name}] {msg}' if attr_name else str(msg))
    return [d for d in details if d]

# VAT 税率映射：前端值 → Ozon API 值
VAT_MAP = {
    '': '0',
    '0': '0',
    '10': '0.1',
    '20': '0.2',
}

# 颜色字典值缓存：{(description_category_id, type_id, attribute_id): {color_name: dictionary_value_id}}
_color_cache = {}

_color_cache_lock = threading.Lock()

# 颜色名在具体类目字典里不存在时的近似取值链。
# 例：类目 17028665/92937 的「Цвет товара」字典共 56 个值，其中
# 没有 камуфляж（迷彩），最接近的可用色只有 хаки / оливковый / зеленый。
# 不换就会因为缺少 dictionary_value_id 整单失败，所以按优先顺序回退。
_COLOR_DICTIONARY_ALIASES = {
    'камуфляж': ('хаки', 'оливковый', 'зеленый'),
    'розовое золото': ('розовый', 'золотой'),
    'шампань': ('бежевый', 'золотой'),
    'серый металлик': ('серый', 'серебристый'),
    'зеркальный': ('серебристый',),
    'перламутровый': ('белый',),
}

# 通用颜色映射（中文→俄语）从通用层导入，便于统一维护
from data.category_mapping_general import translate_color_to_ru as _translate_color_to_ru

def _is_retryable_error(error):
    """判断错误是否值得重试

    不可重试的错误（参数错误、认证错误、业务逻辑错误）：
    - 400 客户端错误（参数格式错误）
    - 401 认证失败
    - 403 权限不足
    - 货币不符（currency_differs_from_contract）
    - 必填字段缺失（error_attribute_values_empty 等）
    - "not_found" 类错误

    可重试的错误（临时性故障）：
    - 网络超时、连接失败
    - 429 速率限制
    - 5xx 服务器错误
    - 未返回 task_id（可能是临时性故障）
    """
    if isinstance(error, OzonAPIError):
        status_code = error.status_code
        message = str(error.message).lower()

        # 不可重试的 HTTP 状态码
        if status_code in (400, 401, 403, 404):
            return False

        # 不可重试的业务错误关键词
        non_retryable_keywords = [
            'currency_differs_from_contract',  # 货币不符
            'not_found',                       # 资源不存在
            'invalid',                         # 参数无效
            'required',                        # 必填字段缺失
            'format',                          # 格式错误
            '已经存在',                         # 商品已存在
            '不存在',                           # 资源不存在
            '未配置',                           # 配置缺失
        ]
        for kw in non_retryable_keywords:
            if kw in message:
                return False

        # 429 速率限制：可重试但需要更长间隔
        if status_code == 429:
            return True

        # 5xx 服务器错误：可重试
        if status_code and status_code >= 500:
            return True

        # 其他 OzonAPIError 默认不可重试（保守策略，避免浪费配额）
        return False

    # 网络相关异常（Timeout、ConnectionError 被包装为 OzonAPIError，但其他异常可能是可重试的）
    error_str = str(error).lower()
    if any(kw in error_str for kw in ['timeout', 'connection', 'timed out', '连接']):
        return True

    # 其他未知错误：不重试（保守策略）
    return False

def _apply_price_offset(product, price_offset):
    try:
        offset = float(price_offset or 0)
    except (TypeError, ValueError):
        offset = 0
    if not offset:
        return product

    for key in ('price', 'oldPrice'):
        value = product.get(key)
        if value not in (None, ''):
            try:
                product[key] = round(float(value) + offset, 2)
            except (TypeError, ValueError):
                pass

    for sku in (product.get('skus') or []):
        if not isinstance(sku, dict):
            continue
        for key in ('price', 'oldPrice'):
            value = sku.get(key)
            if value not in (None, ''):
                try:
                    sku[key] = round(float(value) + offset, 2)
                except (TypeError, ValueError):
                    pass

    return product

def _publish_stage_fields(task, stage, message):
    now = datetime.now(timezone.utc).isoformat()
    history = list((task or {}).get('stageHistory') or [])
    if not history or history[-1].get('stage') != stage:
        history.append({'stage': stage, 'message': message, 'startedAt': now})
    return {'stage': stage, 'stageMessage': message, 'stageUpdatedAt': now, 'stageHistory': history}

def _set_publish_stage(task_id, product, stage, message):
    task = PublishTask.update(task_id, _publish_stage_fields(PublishTask.find_by_id(task_id), stage, message))
    if task:
        _sync_publish_record(product, task)

def _publish_product_fingerprint(product):
    """Publication bookkeeping must not invalidate an unchanged product payload."""
    metadata = {'updatedAt', 'status', 'publishStatus', 'publishTaskId', 'publishError',
                'ozonProductId', 'ozonProductIds'}
    content = {key: value for key, value in product.items() if key not in metadata}
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()

def _publish_product_async(task_id, product_id, platform, store_id=None, publish_mode=None, price_offset=0, max_retries=3):
    """后台线程执行的完整发布流程：图片预处理 → 数据组装 → 调用 Ozon API（含分类重试）

    所有耗时操作（图片下载、数据组装、API 调用）都在后台线程执行，
    避免阻塞 HTTP 请求线程。

    支持断点续传：每完成一个步骤会将进度写入 task.progress 字段。
    重试时（retry_task 调用本函数）若商品未被修改且已组装完成，则跳过
    图片预处理和数据组装，直接复用缓存的 ozon_item 调用 Ozon API。

    Args:
        task_id: 本地发布任务 ID
        product_id: 商品 ID
        platform: 目标平台
        store_id: 目标店铺 ID（用于多店铺发布时透传 Ozon API 凭证和币种）。
                  必须传入，避免误用其他店铺凭证。
        max_retries: Ozon API 调用最大重试次数
    """
    # 注意：本系统使用 JSON 文件存储（threading.Lock 保护）+ SQLite（db.py 直连），
    # 不依赖 Flask-SQLAlchemy，因此后台线程无需 app context。
    # 之前的 `from flask import create_app` 是错误的（Flask 不导出 create_app），
    # 会导致 ImportError 使后台线程立即崩溃，任务永远卡在 pending。

    # === 步骤1: 重新加载商品数据 ===
    product = Product.find_by_id(product_id)
    if not product:
        PublishTask.update(task_id, {
            "status": "failed",
            "error": f'商品不存在: {product_id}',
        })
        return

    # 读取断点续传进度
    task = PublishTask.find_by_id(task_id) or {}
    publish_mode = publish_mode or task.get('publishMode') or task.get('publish_mode')
    price_offset = price_offset if price_offset not in (None, '') else task.get('priceOffset', 0)
    progress = task.get('progress') or {}
    diagnostics = progress.get('diagnostics') or {}
    cached_items = None
    product_fingerprint = _publish_product_fingerprint(product)
    # Compare source content before preprocessing; task/status updates also change updatedAt.
    if (progress.get('step') == 'assembled'
            and progress.get('pricePolicyVersion') == 1
            and progress.get('preparationVersion') == 3
            and (progress.get('productFingerprint') == product_fingerprint
                 if progress.get('productFingerprint') else
                 progress.get('productUpdatedAt') == product.get('updatedAt'))):
        cached_items = progress.get('ozonItems')
        if cached_items is None and progress.get('ozonItem'):
            cached_items = [progress.get('ozonItem')]
        print(f'[发布] 商品 {product_id} 命中断点续传缓存，跳过图片预处理和数据组装')

    # === 步骤2: 图片预处理（并发下载转存） ===
    # 断点续传命中时跳过此步骤
    if cached_items is None:
        _set_publish_stage(task_id, product, 'images', '正在下载并转存商品图片，尚未提交 Ozon')
        try:
            _normalize_product_category_ids(product)
            _apply_price_offset(product, price_offset)
            def persist_image_progress(snapshot):
                PublishTask.update(task_id, {'imageProgress': snapshot})

            img_ok, img_errors = preprocess_images_for_publish(
                product, progress_callback=persist_image_progress, publish_mode=publish_mode)
            if not img_ok:
                error_msg = '图片预处理失败: ' + '; '.join(img_errors[:5])
                PublishTask.update(task_id, {
                    "status": "failed",
                    "error": error_msg,
                })
                Product.update(product_id, {"publishStatus": "failed", "publishError": error_msg})
                _sync_publish_record(product, PublishTask.find_by_id(task_id))
                print(f'[发布] 商品 {product_id} 图片预处理失败: {img_errors[:3]}')
                return
        except Exception as e:
            PublishTask.update(task_id, {
                "status": "failed",
                "error": f'图片预处理异常: {str(e)}',
            })
            Product.update(product_id, {"publishStatus": "failed", "publishError": f'图片预处理异常: {str(e)}'})
            _sync_publish_record(product, PublishTask.find_by_id(task_id))
            print(f'[发布] 商品 {product_id} 图片预处理异常: {e}')
            return

        # === 步骤3: 组装 Ozon 商品数据 ===
        _set_publish_stage(task_id, product, 'assembling', '正在组装商品及校验类目属性，尚未提交 Ozon')
        try:
            with api_request_budget(180):
                # 日志：打印商品属性状态
                raw_attrs = product.get('attributes', [])
                print(f'[发布] 商品 {product_id} attributes 类型: {type(raw_attrs).__name__}, 数量: {len(raw_attrs) if isinstance(raw_attrs, list) else "N/A"}')
                if isinstance(raw_attrs, list):
                    for a in raw_attrs[:10]:
                        if isinstance(a, dict):
                            print(f'  - id={a.get("id")}, name={a.get("name","")}, value={str(a.get("value",""))[:50]}, dict_id={a.get("dictionary_value_id")}, dict_ids={a.get("dictionary_value_ids")}')

                # 按名称匹配补全无 id 的采集属性（扩展一键上架场景）
                # 扩展采集的 attributes 只有 name+value，无 Ozon 属性 id，
                # build_ozon_attributes 会因缺少 id 而丢弃这些属性
                try:
                    _set_publish_stage(task_id, product, 'assembling', '正在匹配类目属性及品牌字典值，尚未提交 Ozon')
                    match_result = match_attributes_by_name(product)
                    if match_result.get('total_no_id', 0) > 0:
                        print(f'[发布] 商品 {product_id} 属性名称匹配: {match_result["matched"]}/{match_result["total_no_id"]} 成功, {match_result["skipped"]} 未匹配')
                except Exception as match_err:
                    print(f'[发布] 商品 {product_id} 属性名称匹配失败（非致命）: {match_err}')

                # 预填必填类目属性（型号名称/品牌/年份/产地等）
                # 确保型号属性(Название модели)存在于 attributes 列表中，以便后续注入 mergeCode
                try:
                    _set_publish_stage(task_id, product, 'assembling', '正在检查并补全必填类目属性，尚未提交 Ozon')
                    prefill_result = prefill_required_attributes(product)
                    if prefill_result.get('prefilled', 0) > 0:
                        print(f'[发布] 商品 {product_id} 预填 {prefill_result["prefilled"]} 个必填属性')
                        # 预填的品牌等字段也可能是字典属性，必须再次转换为
                        # dictionary_value_id 后才能进入最终 payload。
                        match_attributes_by_name(product)
                except Exception as prefill_err:
                    print(f'[发布] 商品 {product_id} 属性预填失败（非致命）: {prefill_err}')

                _set_publish_stage(task_id, product, 'assembling', '正在生成 SKU 商品数据，尚未提交 Ozon')
                ozon_items = build_ozon_product_items(product, store_id=store_id, publish_mode=publish_mode)
                # 字典属性修复提示（纯文本颜色等无法匹配 Ozon 字典时会被丢弃）
                dictionary_warnings = [
                    warning
                    for item in ozon_items
                    for warning in (item.get('_payload_warnings') or [])
                ]
                for item in ozon_items:
                    # 内部提示字段不能发给 Ozon
                    item.pop('_payload_warnings', None)
                normalized_mode = _normalize_publish_mode(publish_mode)
                valid_sku_count = len(_valid_skus(product))
                if normalized_mode == 'split' and valid_sku_count and len(ozon_items) != valid_sku_count:
                    raise ValueError(
                        f'SKU组装数量不一致: ERP={valid_sku_count}, Ozon items={len(ozon_items)}'
                    )
                _set_publish_stage(task_id, product, 'assembling', '正在校验商品、尺寸及类目必填属性，尚未提交 Ozon')
                diagnostics = validate_ozon_product_items(product, ozon_items)
                if dictionary_warnings:
                    diagnostics['warnings'].extend(
                        f'字典属性值不在 Ozon 字典中，已丢弃（请在编辑页重选）: {warning}'
                        for warning in dict.fromkeys(dictionary_warnings)
                    )
                diagnostics['summary'] = {
                    'itemCount': len(ozon_items),
                    'erpSkuCount': valid_sku_count,
                    'offerIds': [item.get('offer_id') for item in ozon_items],
                    'attributeIds': sorted({
                        attr.get('id')
                        for item in ozon_items
                        for attr in (item.get('attributes') or [])
                        if isinstance(attr, dict) and attr.get('id')
                    }),
                    'hasProductColor10096': any(
                        attr.get('id') == 10096
                        for item in ozon_items
                        for attr in (item.get('attributes') or [])
                        if isinstance(attr, dict)
                    ),
                    'hasColorName10097': any(
                        attr.get('id') == 10097
                        for item in ozon_items
                        for attr in (item.get('attributes') or [])
                        if isinstance(attr, dict)
                    ),
                }
                if diagnostics['warnings']:
                    print(f'[发布] 商品 {product_id} payload 警告: {diagnostics["warnings"][:10]}')
                if not diagnostics['valid']:
                    message = 'Payload校验失败: ' + '; '.join(diagnostics['errors'][:12])
                    if dictionary_warnings:
                        hint = '; '.join(dict.fromkeys(dictionary_warnings))[:300]
                        message += f'；这些值不在 Ozon 字典中，请到编辑页重新选择：{hint}'
                    raise ValueError(message)
                first_item = ozon_items[0] if ozon_items else {}
                print(f'[发布] 商品 {product_id} Ozon items 提交: {len(ozon_items)} 个, mode={_normalize_publish_mode(publish_mode) or "auto"}')
                print(f'[发布] 商品 {product_id} Ozon attributes 提交: {len(first_item.get("attributes", []))} 条')
                for a in first_item.get('attributes', [])[:10]:
                    print(f'  → id={a.get("id")}, values={a.get("values", [])}')
        except Exception as e:
            PublishTask.update(task_id, {
                "status": "failed",
                "error": f'商品数据组装失败: {str(e)}',
            })
            Product.update(product_id, {"publishStatus": "failed", "publishError": f'商品数据组装失败: {str(e)}'})
            _sync_publish_record(product, PublishTask.find_by_id(task_id), store_name='')
            print(f'[发布] 商品 {product_id} 数据组装失败: {e}')
            return

        # 保存断点续传进度：组装完成，可跳过前两步
        PublishTask.update(task_id, {
            "progress": {
                "step": "assembled",
                "pricePolicyVersion": 1,
                "preparationVersion": 3,
                "ozonItems": ozon_items,
                "ozonItem": ozon_items[0] if len(ozon_items) == 1 else None,
                "productUpdatedAt": product.get('updatedAt'),
                "productFingerprint": product_fingerprint,
                "publishMode": publish_mode,
                "diagnostics": diagnostics,
            },
        })
    else:
        ozon_items = cached_items

    # === 步骤4: 调用 Ozon API（含令牌桶限流 + 分类重试） ===
    # 解析目标店铺凭证（多店铺发布：按 store_id 取对应 client_id/api_key）
    try:
        if not store_id:
            raise ValueError('缺少目标店铺，请先选择要发布到的 Ozon 店铺')
        from services.ozon_api import _get_store_credentials
        client_id, api_key = _get_store_credentials(store_id)
        if not client_id or not api_key:
            raise ValueError('指定店铺缺少有效凭证，请检查店铺授权')
    except Exception as e:
        error_msg = f'店铺授权信息读取失败: {str(e)}'
        PublishTask.update(task_id, {
            "status": "failed",
            "error": error_msg,
        })
        Product.update(product_id, {
            "publishStatus": "failed",
            "publishError": error_msg,
        })
        _sync_publish_record(product, PublishTask.find_by_id(task_id), store_name='')
        print(f'[发布] 商品 {product_id} {error_msg}')
        return

    last_error = None
    _set_publish_stage(task_id, product, 'submitting', '正在向 Ozon 提交商品，等待平台返回任务 ID')
    for attempt in range(1, max_retries + 1):
        # 令牌桶限流：批量发布时避免触发 Ozon 429 速率限制
        _ozon_rate_limiter.acquire(timeout=60)

        try:
            from models.account import Store
            from services.online_price import verify_before_write
            shop = Store.find_by_store_id(store_id)
            if shop:
                verify_before_write(shop, ozon_items, client_id, api_key, creating=True)
            result = import_products(ozon_items, client_id=client_id, api_key=api_key)
            ozon_task_id = result.get('result', {}).get('task_id')

            if ozon_task_id:
                PublishTask.update(task_id, {
                    **_publish_stage_fields(PublishTask.find_by_id(task_id), 'platform', 'Ozon 已接收，等待平台处理结果'),
                    "status": "processing",
                    "ozonTaskId": ozon_task_id,
                    "error": None,
                    "progress": {
                        "step": "submitted",
                        "ozonTaskId": ozon_task_id,
                        "diagnostics": diagnostics,
                    },
                })
                _sync_publish_record(product, PublishTask.find_by_id(task_id), store_name='')
                print(f'[发布] 商品 {product_id} 提交成功 (task_id={ozon_task_id}, 尝试 {attempt}/{max_retries})')

                return
            else:
                last_error = OzonAPIError('Ozon API 未返回 task_id')
        except OzonAPIError as e:
            last_error = e
            print(f'[发布] 商品 {product_id} 第 {attempt} 次失败: {e.message}')
        except Exception as e:
            last_error = e
            print(f'[发布] 商品 {product_id} 第 {attempt} 次异常: {str(e)}')

        # 分类重试：判断错误是否可重试
        if not _is_retryable_error(last_error):
            print(f'[发布] 商品 {product_id} 错误不可重试，立即终止: {last_error}')
            break

        # 如果不是最后一次尝试，等待后重试（429 速率限制等待更久）
        if attempt < max_retries:
            wait_time = PublishService.RETRY_INTERVAL
            if isinstance(last_error, OzonAPIError) and last_error.status_code == 429:
                wait_time = PublishService.RETRY_INTERVAL * 3  # 速率限制等待更久
            time.sleep(wait_time)

    # 所有重试都失败，标记为 failed（保留 progress 以便手动重试时可复用）
    final_error = f'发布失败: {str(last_error) if last_error else "未知错误"}'
    PublishTask.update(task_id, {
        "status": "failed",
        "error": final_error,
    })
    Product.update(product_id, {
        "publishStatus": "failed",
        "publishError": final_error,
    })
    _sync_publish_record(product, PublishTask.find_by_id(task_id), store_name='')
    print(f'[发布] 商品 {product_id} 发布最终失败: {last_error}')

def publish_task_record_fields(task):
    task = task or {}
    fields = {key: task.get(key) for key in (
        'stage', 'stageMessage', 'stageUpdatedAt', 'lastCheckedAt', 'lastCheckSucceeded',
        'queryLastError', 'checkMessage', 'platformStatuses', 'platformProducts', 'imageProgress',
        'stageHistory', 'skuProgress', 'completedAt', 'stockPush')}
    fields.update(localTaskId=task.get('id'), taskUpdatedAt=task.get('updatedAt'),
                  taskStartedAt=task.get('attemptStartedAt') or task.get('createdAt'),
                  payloadSummary=(((task.get('progress') or {}).get('diagnostics') or {}).get('summary')
                                  if task.get('stage') in ('submitting', 'platform') else None))
    if task.get('status') == 'failed':
        stage = {'images': '图片处理', 'assembling': '数据组装', 'submitting': '提交平台', 'platform': '平台处理'}.get(task.get('stage'), '本地处理')
        fields['stageMessage'] = f'{stage}失败'
    return fields

def _persist_publish_query(task, fields):
    updated = PublishTask.update(task['id'], fields)
    product = Product.find_by_id(task.get('productId'))
    if product and updated:
        _sync_publish_record(product, updated)

def latest_publish_task(tasks, product_id, store_id):
    candidates = [task for task in tasks if task.get('productId') == product_id
                  and str(task.get('storeId') or '') == str(store_id or '')]
    return max(candidates, key=lambda task: (task.get('attemptStartedAt') or task.get('createdAt') or '',
                                            task.get('createdAt') or '', task.get('id') or ''), default=None)

def _update_product_for_publish_task(task, fields):
    """An old platform response must not roll the product back to an earlier attempt."""
    conn = get_connection()
    try:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT data FROM products WHERE id=?', (task.get('productId'),)).fetchone()
        if not row:
            return None
        product = json.loads(row['data'])
        tasks = [json.loads(row['data']) for row in conn.execute(
            'SELECT data FROM publish_tasks WHERE product_id=?', (task.get('productId'),))]
        newest = max(tasks, key=lambda item: (item.get('attemptStartedAt') or item.get('createdAt') or '',
                                             item.get('createdAt') or '', item.get('id') or ''), default=None)
        if newest and newest['id'] != task.get('id'):
            return None
        if all(product.get(key) == value for key, value in fields.items()):
            return product
        product.update(fields, updatedAt=Product.now_iso())
        write_record(conn, 'products', product)
        conn.commit()
        return product
    finally:
        conn.close()

def _sync_publish_record(product, task, store_name=''):
    """创建或更新上架记录（PublishRecord），与 PublishTask 状态同步

    同商品、同店铺复用记录；只有最新一次提交可以更新该记录。
    """
    if not product:
        return None
    product_id = product.get('id')
    if not product_id:
        return None

    task_status = task.get('status', 'pending') if task else 'pending'
    # 排队中（pending）对用户而言就是“发布中”：采集箱徽章此刻显示“发布中”，
    # 上架记录若还停在“待发布”会看起来两边不同步；而且队列里的记录不该再给“发布”按钮（会重复提交）
    record_status = 'processing' if task_status == 'pending' else task_status

    record_data = {
        **publish_task_record_fields(task),
        'productId': product_id,
        'title': product.get('title', ''),
        'price': product.get('price', 0),
        'images': product.get('images', []),
        'status': record_status,
        'platform': 'ozon',
        'storeId': task.get('storeId') if task else None,
        'storeName': store_name,
        # 价格币种：店铺合同币种（与 price 金额同一币种），展示时不能一律写成 ₽
        'currency': (
            _get_store_currency(task.get('storeId') if task else None)
            or product.get('currencyCode')
            or product.get('currency')
            or ''
        ),
        'sourceUrl': product.get('originalUrl', '') or (product.get('sourceLinks', [{}])[0].get('url', '') if product.get('sourceLinks') else ''),
        'sourceName': product.get('sourceName', ''),
        'sourceId': product.get('sourceId', '') or product.get('productId', ''),
        'publisher': product.get('assignee', '') or product.get('publisher', ''),
        'ozonProductId': (task or {}).get('ozonProductId') or product.get('ozonProductId'),
        'ozonTaskId': task.get('ozonTaskId') if task else None,
        'error': task.get('error') if task else None,
        'errors': task.get('errors', []) if task else [],
    }

    conn = get_connection()
    try:
        conn.execute('BEGIN IMMEDIATE')
        records = [json.loads(row['data']) for row in conn.execute(
            'SELECT data FROM publish_records WHERE product_id=?', (product_id,))]
        store_id = (task or {}).get('storeId')
        existing = next((record for record in records
                         if str(record.get('storeId') or '') == str(store_id or '')), None)
        if not existing and store_id:
            existing = next((record for record in records if not record.get('storeId')), None)
        tasks = [json.loads(row['data']) for row in conn.execute(
            'SELECT data FROM publish_tasks WHERE product_id=?', (product_id,))]
        newest = latest_publish_task(tasks, product_id, store_id)
        if newest and newest['id'] != (task or {}).get('id'):
            return existing
        now = PublishRecord.now_iso()
        if existing:
            if not record_data['storeName']:
                record_data['storeName'] = existing.get('storeName', '')
            record = {**existing, **record_data, 'updatedAt': now}
        else:
            record = {**record_data, 'id': PublishRecord.generate_id(), 'createdAt': now, 'updatedAt': now}
        write_record(conn, 'publish_records', record, insert=not existing)
        conn.commit()
        return record
    finally:
        conn.close()

def _verify_skipped_import(items, client_id, api_key, skipped=True):
    """A skipped import says nothing about whether its existing cards are usable."""
    from services.ozon_api import get_product_info_list, resolve_ozon_product_status

    prefix = '本次导入被 Ozon 跳过' if skipped else '已复核 Ozon 当前商品'
    verification = {'status': 'skipped', 'products': [], 'errors': [],
                    'message': prefix + '，尚无法确认商品实际状态'}
    ids = [str(item.get('product_id') or '') for item in items]
    if any(not value.isascii() or not value.isdigit() or int(value) <= 0 for value in ids):
        verification['message'] = prefix + '，未返回有效商品 ID，无法确认商品是否已创建'
        return verification
    if not client_id or not api_key:
        raise ValueError('无法读取目标店铺授权，不能核实被跳过商品的实际状态')

    rows = get_product_info_list(list(dict.fromkeys(ids)), client_id=client_id, api_key=api_key)
    by_id = {str(row.get('id') or row.get('product_id')): row for row in rows if isinstance(row, dict)}
    states = []
    for item, product_id in zip(items, ids):
        info = by_id.get(product_id)
        if not info or (item.get('offer_id') and str(info.get('offer_id')) != str(item['offer_id'])):
            continue
        state, label = resolve_ozon_product_status(info)
        statuses = info.get('statuses') or {}
        visibility = info.get('visibility_details') or {}
        created = statuses.get('is_created') is True or bool(info.get('sku'))
        if state in ('ready', 'onsale') and not created:
            state = 'unknown'
        states.append(state)
        verification['products'].append({
            'productId': product_id, 'offerId': item.get('offer_id'), 'sku': info.get('sku'),
            'status': state, 'statusName': label, 'moderation': statuses.get('moderate_status'),
            'validation': statuses.get('validation_status'), 'hasStock': visibility.get('has_stock'),
        })
        errors = _format_ozon_errors(info.get('errors'))
        if state in ('rejected', 'update_failed', 'archived', 'offline') and not errors:
            errors = [statuses.get('status_description') or label or state]
        verification['errors'].extend(f"{item.get('offer_id') or product_id}: {error}" for error in errors)
        verification['products'][-1]['errors'] = errors

    count = len(items)
    if len(states) != count or 'unknown' in states:
        verification['message'] = f'{prefix}，仅核实 {len(states)}/{count} 个 SKU，无法确认全部商品状态'
        return verification
    if verification['errors']:
        verification.update(status='published_with_errors', message=prefix + '；已有商品存在问题：'
                            + '; '.join(verification['errors']))
    elif 'reviewing' in states:
        verification.update(status='processing', message=f'{prefix}；已核实 {count} 个 SKU，部分仍在审核或处理中')
    elif all(state in ('ready', 'onsale') for state in states):
        approved = all(row['moderation'] == 'approved' and row['validation'] == 'success'
                       for row in verification['products'])
        message = f'{prefix}；已核实 {count} 个 SKU 已创建' + ('并审核通过' if approved else '')
        no_stock = sum(row['hasStock'] is False for row in verification['products'])
        if no_stock:
            message += f'；其中 {no_stock} 个 SKU 当前无库存，请同步库存后销售'
        verification.update(status='published', message=message)
    return verification

class PublishService:
    """发布任务管理服务

    支持异步发布和失败重试。发布任务通过线程池在后台执行，
    避免阻塞 HTTP 请求线程，批量发布时尤为关键。
    """

    # 发布失败最大重试次数
    MAX_RETRIES = 3
    # 重试间隔（秒）
    RETRY_INTERVAL = 5
    # 排队超过该时长仍无 Ozon taskId → 视为后台线程已死，重新入队
    STALE_PENDING_MINUTES = 30
    # 单个任务最多自动恢复次数，超过直接标 failed（避免无限重试）
    MAX_RECOVER_ATTEMPTS = 2

    @staticmethod
    def create_task(product_id, platform='ozon', store_id=None, publish_mode=None, price_offset=0, inventory_target=None, reviewed_at=None):
        """创建发布任务并异步提交到 Ozon

        流程（全异步，HTTP 请求立即返回）：
        1. 验证商品存在
        2. 创建本地任务记录（status=pending）
        3. 提交到后台线程池：图片预处理 → 数据组装 → 调用 Ozon API（含分类重试）
        4. 立即返回任务对象，前端通过轮询查询状态

        所有耗时操作（图片下载、数据组装、API 调用）均在后台线程执行，
        HTTP 请求不会阻塞，批量发布时尤为关键。

        :param product_id: 商品 ID
        :param platform: 目标平台
        :param store_id: 目标店铺 ID（多店铺发布时透传 API 凭证和币种）。
        :return: 任务对象
        """
        # 验证商品存在
        product = Product.find_by_id(product_id)
        if not product:
            raise ValueError(f'商品不存在: {product_id}')
        if not store_id:
            raise ValueError('请选择要发布到的 Ozon 店铺')

        # Reserve under the SQLite write lock, including the product pointer.
        # Two tabs/requests must not create or enqueue the same publication twice.
        conn = get_connection()
        try:
            conn.execute('BEGIN IMMEDIATE')
            scope, args = business_filter('products')
            row = conn.execute('SELECT data FROM products WHERE id=?' + (' AND ' + scope if scope else ''),
                               [product_id, *args]).fetchone()
            if not row:
                raise ValueError(f'商品不存在: {product_id}')
            product = json.loads(row['data'])
            if reviewed_at is not None and reviewed_at != product.get('updatedAt'):
                raise ValueError('商品已变化，请重新检查库存')
            active = conn.execute(
                "SELECT data FROM publish_tasks WHERE product_id=? AND status IN ('pending','processing')",
                (product_id,),
            ).fetchall()
            for row in active:
                existing = json.loads(row['data'])
                if str(existing.get('storeId')) == str(store_id) and existing.get('platform', 'ozon') == platform:
                    conn.rollback()
                    return {**existing, 'reused': True}
                raise ValueError('该商品正在发布到其他店铺，请等待当前任务结束')
            now = PublishTask.now_iso()
            task = {
                **_publish_stage_fields(None, 'queued', '任务已进入队列，等待后台处理'),
                'id': PublishTask.generate_id(), 'createdAt': now, 'updatedAt': now,
                'productId': product_id, 'platform': platform, 'storeId': store_id,
                'publishMode': _normalize_publish_mode(publish_mode) or publish_mode,
                'priceOffset': price_offset, 'status': 'pending',
                'stockRequest': _publish_stock_snapshot(product),
                'error': None, 'ozonProductId': None, 'ozonTaskId': None,
            }
            if inventory_target is not None:
                task['inventoryTarget'] = inventory_target
                if inventory_target == 'skip':
                    task['stockRequest'] = {}
                else:
                    task['stockRequest']['stockWarehouseId'] = inventory_target
            write_record(conn, 'publish_tasks', task, insert=True)
            product.update(publishStatus='processing', publishTaskId=task['id'], updatedAt=now)
            write_record(conn, 'products', product)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

        # 创建/更新上架记录
        store_name = ''
        if store_id:
            from models.account import Store
            store = Store.find_by_store_id(store_id)
            if store:
                store_name = store.get('alias') or store.get('store_name', '') or store.get('name', '')
        try:
            _sync_publish_record(product, task, store_name=store_name)
            _executor.submit(_publish_product_async, task['id'], product_id, platform, store_id, publish_mode, price_offset)
        except Exception:
            # A failed enqueue must release the reservation so a manual retry is possible.
            task = PublishTask.update(task['id'], {'status': 'failed', 'error': '后台发布任务启动失败，请重试'})
            Product.update(product_id, {'publishStatus': 'failed'})
            _sync_publish_record(product, task, store_name=store_name)

        return PublishTask.find_by_id(task['id']) or task

    @staticmethod
    def retry_task(task_id):
        """重试失败的发布任务（支持断点续传）

        将 failed 状态的任务重新提交到后台线程池。
        若任务在失败前已完成"图片预处理 + 数据组装"（task.progress.step == 'assembled'），
        且商品未被修改，则跳过前两步直接调用 Ozon API，节省图片下载和组装时间。

        :param task_id: 失败的发布任务 ID
        :return: 更新后的任务对象
        :raises ValueError: 任务不存在或不可重试
        """
        task = PublishTask.find_by_id(task_id)
        if not task:
            raise ValueError(f'任务不存在: {task_id}')

        # 仅允许 failed 状态的任务重试
        if task.get('status') not in ('failed',):
            raise ValueError(f'任务当前状态为 {task.get("status")}，仅 failed 状态可重试')

        product_id = task.get('productId')
        platform = task.get('platform', 'ozon')
        store_id = task.get('storeId')  # 复用任务创建时的目标店铺
        publish_mode = task.get('publishMode') or task.get('publish_mode')
        price_offset = task.get('priceOffset', 0)

        # 已成功提交到 Ozon（有 ozonTaskId）则不应重试，改为查询状态
        if task.get('ozonTaskId'):
            raise ValueError('任务已提交到 Ozon，请使用状态查询而非重试')

        # Serialize retries against both new submissions and concurrent retries.
        conn = get_connection()
        try:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT data FROM publish_tasks WHERE id=?', (task_id,)).fetchone()
            current = json.loads(row['data']) if row else None
            if not current or current.get('status') != 'failed' or current.get('ozonTaskId'):
                raise ValueError('任务状态已变化，请刷新上架记录后重试')
            active = conn.execute(
                "SELECT id FROM publish_tasks WHERE product_id=? AND status IN ('pending','processing') LIMIT 1",
                (product_id,),
            ).fetchone()
            if active:
                raise ValueError('该商品已有发布任务正在执行，请等待任务结束')
            scope, args = business_filter('products')
            row = conn.execute('SELECT data FROM products WHERE id=?' + (' AND ' + scope if scope else ''),
                               [product_id, *args]).fetchone()
            if not row:
                raise ValueError(f'商品不存在: {product_id}')
            product = json.loads(row['data'])
            now = PublishTask.now_iso()
            current.update(status='pending', error=None, errors=[], updatedAt=now, attemptStartedAt=now)
            current.update(_publish_stage_fields(None, 'queued', '重试任务已进入队列，等待后台处理'),
                           imageProgress=None, skuProgress=[], completedAt=None, stockPush=None, stockPushed=False,
                           stockRequest=task['stockRequest'] if 'inventoryTarget' in task else _publish_stock_snapshot(product),
                           lastCheckedAt=None, lastCheckSucceeded=None, queryLastError=None,
                           checkMessage=None, platformStatuses=[], platformProducts=[])
            product.update(publishStatus='processing', publishTaskId=task_id, updatedAt=now)
            write_record(conn, 'publish_tasks', current)
            write_record(conn, 'products', product)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

        # 同步上架记录状态
        product = Product.find_by_id(product_id)
        if product:
            _sync_publish_record(product, PublishTask.find_by_id(task_id), store_name='')

        # 重新提交到后台线程池
        try:
            _executor.submit(_publish_product_async, task_id, product_id, platform, store_id, publish_mode, price_offset)
        except Exception:
            PublishTask.update(task_id, {'status': 'failed', 'error': '后台发布任务启动失败，请重试'})
            Product.update(product_id, {'publishStatus': 'failed'})
            _sync_publish_record(product, PublishTask.find_by_id(task_id), store_name='')

        return PublishTask.find_by_id(task_id)

    @staticmethod
    def check_status(task, allow_stock_write=True, check_inventory=True):
        """
        查询 Ozon 发布任务的真实状态
        :param task: 发布任务对象
        :return: 状态信息字典
        """
        ozon_task_id = task.get('ozonTaskId')
        if not ozon_task_id:
            return {'status': task.get('status', 'pending'), 'message': '无Ozon任务ID'}

        # 多店铺发布：从任务记录读取目标店铺凭证
        store_id = task.get('storeId')
        client_id, api_key = (None, None)
        # 调用 Ozon API 查询真实状态
        try:
            if store_id:
                from services.ozon_api import _get_store_credentials
                client_id, api_key = _get_store_credentials(store_id)
            result = get_import_info(ozon_task_id, client_id=client_id, api_key=api_key)
            checked_at = datetime.now(timezone.utc).isoformat()
            items = result.get('result', {}).get('items', [])

            if not items:
                message = '已查询 Ozon，平台尚未返回商品处理结果'
                fields = {'status': 'processing', 'completedAt': None, 'lastCheckedAt': checked_at, 'lastCheckSucceeded': True,
                          'queryLastError': None, 'checkMessage': message, 'platformStatuses': []}
                _persist_publish_query(task, fields)
                return {**fields, 'message': message, 'querySuccess': True}

            statuses = [str(item.get('status', '') or '').strip().lower() for item in items]
            all_errors = []
            for item in items:
                for err in (item.get('errors') or []):
                    all_errors.append(err)

            product_ids = [str(item.get('product_id')) for item in items if item.get('product_id')]
            error_details = _format_ozon_errors(all_errors)
            skipped_verification = None
            if statuses and all(status == 'skipped' for status in statuses) and not all_errors:
                skipped_verification = _verify_skipped_import(items, client_id, api_key)
                error_details.extend(skipped_verification['errors'])
            elif (all_errors and product_ids and statuses and
                  all(status in OZON_IMPORT_SUCCESS_STATUSES for status in statuses)):
                # Import task errors are a historical receipt. The seller may
                # already have repaired pictures or moderation in Ozon itself.
                current = _verify_skipped_import(items, client_id, api_key, skipped=False)
                if current['status'] != 'skipped':
                    skipped_verification = current
                    error_details = list(current['errors'])

            if skipped_verification:
                local_status = skipped_verification['status']
            elif any(status in OZON_IMPORT_PROCESSING_STATUSES for status in statuses):
                # Keep polling until every SKU finishes, even if another SKU has failed.
                local_status = 'processing'
            elif all_errors and product_ids:
                local_status = 'published_with_errors'
            elif all_errors:
                local_status = 'failed'
            elif statuses and all(status in OZON_IMPORT_SUCCESS_STATUSES for status in statuses) and not all_errors:
                local_status = 'published'
            elif product_ids and (all_errors or any(status in OZON_IMPORT_SUCCESS_STATUSES for status in statuses)):
                local_status = 'published_with_errors'
            elif any(status in OZON_IMPORT_FAILED_STATUSES for status in statuses):
                local_status = 'failed'
            elif all(status == 'skipped' for status in statuses):
                local_status = 'skipped'
            else:
                local_status = 'processing'

            # 更新本地任务状态
            update_data = {'status': local_status, 'error': None, 'errors': [], 'queryLastError': None, 'lastCheckedAt': checked_at,
                           'lastCheckSucceeded': True, 'platformStatuses': statuses[:20],
                           'skuProgress': [{'offerId': item.get('offer_id'), 'productId': item.get('product_id'),
                                            'status': str(item.get('status') or '').strip().lower(),
                                            'errors': (next((row['errors'] for row in skipped_verification['products']
                                                             if row['offerId'] == item.get('offer_id')), [])
                                                       if skipped_verification else _format_ozon_errors(item.get('errors') or []))} for item in items],
                           'platformProducts': skipped_verification['products'] if skipped_verification else [],
                           'checkMessage': f'Ozon 返回状态：{", ".join(statuses) or "未返回状态"}'}
            update_data['completedAt'] = (task.get('completedAt') or checked_at) if local_status not in ('pending', 'processing') else None
            if skipped_verification:
                update_data['checkMessage'] = skipped_verification['message']

            product = Product.find_by_id(task.get('productId'))
            if local_status in ('published', 'published_with_errors') and product and check_inventory:
                stock_push = sync_publish_inventory(task, product, items,
                                                    allow_write=allow_stock_write and (
                                                        not skipped_verification or isinstance(task.get('stockRequest'), dict)))
                if not stock_push and skipped_verification and any(
                        row.get('hasStock') is False for row in skipped_verification['products']):
                    if any(row['stock'] > 0 for row in _local_sku_stock_items(product, items)):
                        stock_push = {'status': 'failed', 'pushed': 0, 'verified': 0, 'rows': [],
                                      'errors': ['商品已创建，但本地库存修改未提交'],
                                      'message': '本次导入未修改库存；本地已填写库存，请点击“同步库存”选择仓库并提交'}
                if stock_push:
                    update_data['stockPush'] = stock_push
                    update_data['stockPushed'] = stock_push.get('status') == 'verified'
                    stock_message = stock_push.get('message') or ''
                    if stock_push.get('status') in ('failed', 'partial', 'submitted'):
                        local_status = update_data['status'] = 'published_with_errors'
                        error_details.append(stock_message or '库存尚未回读确认，请同步库存')
                    if stock_message:
                        if skipped_verification and skipped_verification['status'] == 'published':
                            update_data['checkMessage'] = skipped_verification['message'].split('；其中 ')[0]
                        update_data['checkMessage'] += '；' + stock_message

            if local_status in ('published', 'published_with_errors'):
                if product_ids:
                    update_data['ozonProductId'] = product_ids[0]
                    update_data['ozonProductIds'] = product_ids
                    _update_product_for_publish_task(task, {
                        'status': 'published',
                        'publishStatus': local_status,
                        'ozonProductId': product_ids[0],
                        'ozonProductIds': product_ids,
                        'publishError': '; '.join(error_details) if error_details else None,
                    })

                # 收集错误详情
                if error_details:
                    update_data['errors'] = error_details
                    # published_with_errors 也要给一条文本摘要：
                    # 否则上架记录里只能看到“已发布”，看不到 Ozon 审核拒绝原因。
                    if local_status == 'published_with_errors':
                        update_data['error'] = '; '.join(error_details)

            elif local_status == 'failed':
                error_msg = '; '.join(error_details) if error_details else f'发布失败（Ozon状态: {", ".join(statuses) or "未知"}）'
                update_data['error'] = error_msg
                _update_product_for_publish_task(task, {
                    'publishStatus': 'failed',
                    'publishError': error_msg,
                })

            elif local_status == 'skipped':
                _update_product_for_publish_task(task, {
                    'publishStatus': 'skipped',
                })

            elif local_status == 'processing':
                update_data['errors'] = error_details
                update_data['error'] = '; '.join(error_details) if error_details else None
                _update_product_for_publish_task(task, {
                    'publishStatus': 'processing', 'publishError': update_data['error'],
                })

            PublishTask.update(task['id'], update_data)

            # 同步上架记录
            updated_task = PublishTask.find_by_id(task['id'])
            product = Product.find_by_id(task.get('productId'))
            if product and updated_task:
                _sync_publish_record(product, updated_task, store_name='')

            message_map = {
                'published': f'发布成功 (Ozon ID: {update_data.get("ozonProductId", "-")})',
                'published_with_errors': f'已创建但需修正 (Ozon ID: {update_data.get("ozonProductId", "-")})',
                'processing': 'Ozon正在审核中...',
                'failed': update_data.get('error', '发布失败'),
                'skipped': '商品被 Ozon 跳过',
            }

            response = {
                'status': local_status,
                'message': update_data['checkMessage'] if update_data.get('stockPush') or skipped_verification else message_map.get(local_status, '未知状态'),
                'querySuccess': True,
                'error': update_data['error'],
                'errors': update_data['errors'],
                **{key: update_data[key] for key in ('lastCheckedAt', 'lastCheckSucceeded', 'queryLastError', 'platformStatuses', 'platformProducts', 'checkMessage', 'skuProgress', 'completedAt', 'stockPush', 'stockPushed') if key in update_data},
            }
            if product_ids:
                response['ozonProductId'] = product_ids[0]
            if update_data.get('errors'):
                response['errors'] = update_data['errors']

            return response

        except OzonAPIError as e:
            error_msg = f'状态查询失败: {str(e.message)}'
            fields = {'queryLastError': error_msg, 'lastCheckSucceeded': False,
                      'lastCheckedAt': datetime.now(timezone.utc).isoformat()}
            _persist_publish_query(task, fields)
            return {**fields, 'status': task.get('status') or 'processing', 'message': error_msg, 'querySuccess': False}
        except Exception as e:
            error_msg = f'状态查询异常: {str(e)}'
            fields = {'queryLastError': error_msg, 'lastCheckSucceeded': False,
                      'lastCheckedAt': datetime.now(timezone.utc).isoformat()}
            _persist_publish_query(task, fields)
            return {**fields, 'status': task.get('status') or 'processing', 'message': error_msg, 'querySuccess': False}

    @staticmethod
    def batch_refresh(tasks):
        """批量刷新多个任务的状态"""
        results = []
        for task in tasks:
            result = PublishService.check_status(task)
            results.append(result)
        return results

    @staticmethod
    def get_processing_tasks():
        """获取所有处于 processing 状态的发布任务（供后台轮询使用）"""
        all_tasks = PublishTask.find_all()
        return [t for t in all_tasks if t.get('status') == 'processing' and t.get('ozonTaskId')]

    @staticmethod
    def refresh_all_processing():
        """刷新所有 processing 状态的发布任务（后台定时调用）

        遍历所有 processing 状态的任务，调用 check_status 更新状态。
        返回更新数量统计。
        """
        tasks = PublishService.get_processing_tasks()
        updated = 0
        for task in tasks:
            try:
                result = PublishService.check_status(task)
                if result.get('status') != 'processing':
                    updated += 1
            except Exception as e:
                print(f'[后台轮询] 任务 {task.get("id")} 刷新失败: {e}')
        if updated > 0:
            print(f'[后台轮询] 共刷新 {len(tasks)} 个任务，{updated} 个状态已更新')
        return {'total': len(tasks), 'updated': updated}

    @staticmethod
    def refresh_recent_published():
        """Bounded, restart-aware checks for delayed Ozon moderation results."""
        stats = dict(checked=0, succeeded=0, changed=0, failed=0, recovered=0)
        if not _recent_verify_lock.acquire(blocking=False):
            return stats
        try:
            now = time.time()
            cutoff = datetime.fromtimestamp(now - RECENT_PUBLISHED_VERIFY_SECONDS, timezone.utc).isoformat()
            tasks = []
            for task in PublishTask.find_recent_published(cutoff):
                created = _parse_iso_timestamp(task.get('createdAt') or task.get('updatedAt'))
                if (task.get('id') and task.get('ozonTaskId')
                        and task.get('status') in ('published', 'published_with_errors')
                        and created is not None and 0 <= now - created <= RECENT_PUBLISHED_VERIFY_SECONDS):
                    tasks.append(task)
            active_ids = {task['id'] for task in tasks}
            for task_id in list(_recent_verify_at):
                if task_id not in active_ids:
                    del _recent_verify_at[task_id]
            # Oldest checked first, so a large batch cannot starve newer candidates.
            tasks.sort(key=lambda task: (_recent_verify_last_checked(task), task['id']))
            for task in tasks:
                if stats['checked'] >= RECENT_VERIFY_BATCH_SIZE:
                    break
                if now - _recent_verify_last_checked(task) < _recent_verify_interval(task, now):
                    continue
                _recent_verify_at[task['id']] = now
                stats['checked'] += 1
                failures = _recent_verify_failures(task)
                try:
                    result = PublishService.check_status(task)
                    if not isinstance(result, dict) or not isinstance(result.get('querySuccess'), bool):
                        raise ValueError('复核未返回有效的查询结果')
                except Exception as exc:
                    result = {'querySuccess': False, 'queryLastError': str(exc)}
                    _persist_publish_query(task, {
                        'lastCheckedAt': datetime.fromtimestamp(now, timezone.utc).isoformat(),
                        'lastCheckSucceeded': False, 'queryLastError': str(exc),
                    })
                if not isinstance(result, dict) or result.get('querySuccess') is not True:
                    stats['failed'] += 1
                    PublishTask.update(task['id'], {'backgroundVerifyFailures': min(failures + 1, 32)})
                    continue
                stats['succeeded'] += 1
                if failures:
                    PublishTask.update(task['id'], {'backgroundVerifyFailures': 0})
                    stats['recovered'] += 1
                if _publish_verification_state(task) != _publish_verification_state({**task, **result}):
                    stats['changed'] += 1
            # Identical successful checks are silent. A completed call is not
            # necessarily a successful platform query; report those separately.
            if stats['changed'] or stats['recovered']:
                print(f"[后台复核] 查询成功 {stats['succeeded']} 个，状态变化 {stats['changed']} 个，查询恢复 {stats['recovered']} 个")
            if stats['failed']:
                print(f"[后台复核] 查询失败 {stats['failed']}/{stats['checked']} 个，保留上次状态并退避重试；详情见上架记录")
            return stats
        finally:
            _recent_verify_lock.release()

    @staticmethod
    def recover_stale_tasks(max_age_minutes=None):
        """回收卡在队列里的发布任务（后台轮询调用）

        正常提交 1~2 分钟就能拿到 Ozon taskId。超过阈值还是 `pending` /
        `processing` 且没有 taskId，说明后台线程已经没了（进程重启、线程池异常），
        不处理的话采集箱会一直显示“发布中”、上架记录也永远不动。

        恢复次数超过 MAX_RECOVER_ATTEMPTS 就直接标 failed，避免无限重试。
        """
        limit_minutes = max_age_minutes or PublishService.STALE_PENDING_MINUTES
        now = time.time()
        recovered = 0
        failed = 0

        for task in PublishTask.find_all():
            if task.get('status') not in ('pending', 'processing'):
                continue
            if task.get('ozonTaskId'):
                continue
            stamp = _parse_iso_timestamp(task.get('updatedAt') or task.get('createdAt'))
            if stamp is None or now - stamp < limit_minutes * 60:
                continue

            task_id = task.get('id')
            product_id = task.get('productId')
            attempts = int(task.get('recoverCount') or 0)
            if attempts >= PublishService.MAX_RECOVER_ATTEMPTS or not product_id:
                message = (
                    '发布任务长时间未提交到 Ozon（后台线程可能已退出），请重新发布'
                    if product_id else '任务缺少 productId，无法恢复'
                )
                PublishTask.update(task_id, {'status': 'failed', 'error': message})
                if product_id:
                    Product.update(product_id, {'publishStatus': 'failed', 'publishError': message})
                product = Product.find_by_id(product_id) if product_id else None
                if product:
                    _sync_publish_record(product, PublishTask.find_by_id(task_id), store_name='')
                failed += 1
                print(f'[后台恢复] 任务 {task_id} 多次恢复失败，已标记 failed')
                continue

            PublishTask.update(task_id, {'recoverCount': attempts + 1})
            _executor.submit(
                _publish_product_async,
                task_id,
                product_id,
                task.get('platform', 'ozon'),
                task.get('storeId'),
                task.get('publishMode') or task.get('publish_mode'),
                task.get('priceOffset', 0),
            )
            recovered += 1
            print(f'[后台恢复] 重新入队卡住的发布任务 {task_id} (商品 {product_id}，第 {attempts + 1} 次)')

        return {'recovered': recovered, 'failed': failed}

    @staticmethod
    def recover_stuck_tasks():
        """恢复卡住的发布任务（启动时调用）

        服务重启后，所有尚未拿到 Ozon taskId 的任务（线程池已丢失或提交前异常）需要重新入队。
        - pending/processing 且无 ozonTaskId：重新提交到后台线程池
        - processing 且有 ozonTaskId：交给后台轮询线程刷新状态

        Returns:
            dict: {'requeued': int, 'total': int}
        """
        all_tasks = PublishTask.find_all()
        stuck = [
            t for t in all_tasks
            if t.get('status') in ('pending', 'processing') and not t.get('ozonTaskId')
        ]
        if not stuck:
            return {'requeued': 0, 'total': 0}

        requeued = 0
        for task in stuck:
            task_id = task.get('id')
            product_id = task.get('productId')
            platform = task.get('platform', 'ozon')
            store_id = task.get('storeId')  # 恢复时复用任务创建时的目标店铺
            publish_mode = task.get('publishMode') or task.get('publish_mode')
            price_offset = task.get('priceOffset', 0)
            if not product_id:
                PublishTask.update(task_id, {
                    'status': 'failed',
                    'error': '任务缺少 productId，无法恢复',
                })
                continue
            # 重新提交到后台线程池
            _executor.submit(_publish_product_async, task_id, product_id, platform, store_id, publish_mode, price_offset)
            requeued += 1
            print(f'[启动恢复] 重新入队任务 {task_id} (商品 {product_id})')

        if requeued > 0:
            print(f'[启动恢复] 共重新入队 {requeued} 个卡住的发布任务')
        return {'requeued': requeued, 'total': len(stuck)}
