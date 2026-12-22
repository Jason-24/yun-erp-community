# Modified by Yun-ERP maintainers for the local, authenticated community edition.
"""
Ozon Seller API 服务层
封装与 Ozon 平台的 API 交互，包括类目树拉取、特征拉取等
"""
import requests
import json
import os
import time
from services.task_cancellation import check_cancelled
from config import DATA_DIR
import threading
from contextlib import contextmanager

import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

OZON_API_BASE = 'https://api-seller.ozon.ru'

_api_observer = threading.local()


def _request_budget_remaining():
    deadline = getattr(_api_observer, 'deadline', None)
    if deadline is None:
        return 30
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise OzonAPIError('类目属性组装超过时间限制，请检查 Ozon 网络连接或在编辑页选择品牌等字典值后重试')
    return min(30, remaining)


@contextmanager
def api_request_budget(seconds):
    """Bound all sequential API waits in this worker without affecting other jobs."""
    previous = getattr(_api_observer, 'deadline', None)
    deadline = time.monotonic() + seconds
    _api_observer.deadline = min(previous, deadline) if previous is not None else deadline
    try:
        yield
        _request_budget_remaining()
    finally:
        _api_observer.deadline = previous


@contextmanager
def observe_api_calls(callback):
    """Observe only this worker's calls; never expose credentials or request bodies."""
    previous = getattr(_api_observer, 'callback', None)
    _api_observer.callback = callback
    try:
        yield
    finally:
        _api_observer.callback = previous


@contextmanager
def reuse_api_connections(function):
    """One reusable HTTP session per batch worker, closed after all workers exit.

    Requests still use the common rate limiter and explicit credentials. A Session
    is never shared between concurrent threads and no request is retried implicitly.
    """
    local = threading.local()
    sessions = []
    lock = threading.Lock()

    def wrapped(*args, **kwargs):
        check_cancelled()
        session = getattr(local, 'session', None)
        if session is None:
            session = requests.Session()
            local.session = session
            with lock:
                sessions.append(session)
        previous = getattr(_api_observer, 'http_session', None)
        _api_observer.http_session = session
        try:
            return function(*args, **kwargs)
        finally:
            _api_observer.http_session = previous

    try:
        yield wrapped
    finally:
        for session in sessions:
            session.close()


def _notify_api(event, **details):
    callback = getattr(_api_observer, 'callback', None)
    if callback:
        callback(event, **details)

# 本地缓存目录
CACHE_DIR = os.path.join(DATA_DIR, 'cache')
os.makedirs(CACHE_DIR, exist_ok=True)

# ========== 内存缓存 ==========
_memory_cache = {}  # key -> { data, expire_at }

# 缓存 TTL 配置（秒）
CACHE_TTL = {
    'category_tree': 3600 * 24,      # 类目树：24小时
    'attributes': 3600 * 6,           # 属性列表：6小时
    'attribute_values': 3600 * 24,    # 字典值：24小时
}


class OzonAPIError(Exception):
    """Ozon API 调用异常"""
    def __init__(self, message, status_code=None, retry_after=None):
        self.message = message
        self.status_code = status_code
        self.retry_after = retry_after
        super().__init__(self.message)


class OzonLocalRateLimitError(OzonAPIError):
    """The local request queue timed out before any HTTP request was sent."""
    def __init__(self, message):
        super().__init__(message, status_code=429)


class RateLimiter:
    """令牌桶限流器（Token Bucket）
    
    支持配置 RPS（每秒请求数）和 burst（突发请求数）
    线程安全，适用于多线程并发场景
    """
    def __init__(self, rate=1.0, burst=3):
        """
        Args:
            rate: 每秒允许的请求数（RPS）
            burst: 令牌桶容量（允许的最大突发请求数）
        """
        self.rate = float(rate)  # 每秒补充令牌数
        self.burst = int(burst)  # 令牌桶容量
        self.tokens = float(burst)  # 当前令牌数
        self.last_update = time.time()
        self.lock = threading.Lock()
    
    def acquire(self, timeout=30):
        """获取一个令牌（阻塞等待）
        
        Args:
            timeout: 最大等待时间（秒），超时抛出异常
        
        Returns:
            float: 实际等待时间（秒）
        """
        deadline = time.time() + timeout
        wait_time = 0
        
        while True:
            with self.lock:
                now = time.time()
                # 根据时间流逝补充令牌
                elapsed = now - self.last_update
                self.tokens = min(self.burst, self.tokens + elapsed * self.rate)
                self.last_update = now
                
                # 如果有令牌，立即返回
                if self.tokens >= 1.0:
                    self.tokens -= 1.0
                    return wait_time
                
                # 计算需要等待多久才能获得 1 个令牌
                need_wait = (1.0 - self.tokens) / self.rate
            
            # 检查是否超时
            if now + need_wait > deadline:
                raise OzonLocalRateLimitError(f'本地请求队列等待超时（{timeout}秒），请稍后重试')
            
            # 等待令牌补充
            check_cancelled()
            time.sleep(min(need_wait, 0.1))  # 最多睡 0.1 秒，避免长时间阻塞
            wait_time += need_wait
    
    def try_acquire(self):
        """尝试获取令牌（非阻塞）
        
        Returns:
            bool: 是否成功获取令牌
        """
        with self.lock:
            now = time.time()
            elapsed = now - self.last_update
            self.tokens = min(self.burst, self.tokens + elapsed * self.rate)
            self.last_update = now
            
            if self.tokens >= 1.0:
                self.tokens -= 1.0
                return True
            return False


# 全局限流器（单例，跨线程共享）
_rate_limiter = None
_limiter_lock = threading.Lock()


def _get_rate_limiter():
    """获取全局限流器（懒加载）"""
    global _rate_limiter
    if _rate_limiter is None:
        with _limiter_lock:
            if _rate_limiter is None:
                from config import Config
                # 从配置读取 RPS 和 BURST
                rate = float(os.environ.get('OZON_API_RPS', '1'))
                burst = int(os.environ.get('OZON_API_BURST', '3'))
                _rate_limiter = RateLimiter(rate=rate, burst=burst)
                print(f'[Ozon API] 限流器初始化: {rate} RPS, burst={burst}')
    return _rate_limiter


def _get_store_credentials(store_id=None):
    """获取店铺的 API 凭证，优先使用指定店铺，否则取第一个可用店铺

    api_key 在数据库中加密存储，此处解密后返回明文供 API 调用使用。
    """
    from models.account import Store
    from utils.security import decrypt_secret

    if store_id:
        store = Store.find_by_store_id(store_id)
    else:
        stores = Store.find_all(auth_status='active')
        store = stores[0] if stores else None

    if not store:
        return None, None

    client_id = store.get('client_id') or store.get('store_id')
    # 解密 api_key（兼容历史明文数据）
    api_key = decrypt_secret(store.get('api_key'))

    if not client_id or not api_key:
        return None, None

    return str(client_id), api_key


def _call_ozon_api(endpoint, body, client_id=None, api_key=None, skip_rate_limit=False):
    """调用 Ozon Seller API（带限流保护）
    
    Args:
        endpoint: API 端点路径
        body: 请求体
        client_id: 店铺 Client-Id
        api_key: 店铺 API Key
        skip_rate_limit: 是否跳过限流（仅用于紧急情况，默认 False）
    
    Returns:
        dict: API 响应数据
    """
    check_cancelled()
    _request_budget_remaining()
    if not client_id or not api_key:
        client_id, api_key = _get_store_credentials()

    if not client_id or not api_key:
        raise OzonAPIError('未配置 Ozon API 凭证，请先在店铺管理中添加 API Key', 401)

    # 限流保护：获取令牌后才能发起请求
    if not skip_rate_limit:
        limiter = _get_rate_limiter()
        _notify_api('waiting', endpoint=endpoint)
        wait_started = time.monotonic()
        try:
            limiter.acquire(timeout=_request_budget_remaining())
        except OzonAPIError:
            _notify_api('local_timeout', endpoint=endpoint)
            raise
        wait_time = time.monotonic() - wait_started
        _notify_api('admitted', endpoint=endpoint, wait_seconds=wait_time)
        if wait_time > 0.1:
            print(f'[Ozon API] 限流等待 {wait_time:.2f}秒')

    headers = {
        'Client-Id': client_id,
        'Api-Key': api_key,
        'Content-Type': 'application/json',
    }

    url = f'{OZON_API_BASE}{endpoint}'
    try:
        check_cancelled()
        _notify_api('request', endpoint=endpoint)
        transport = getattr(_api_observer, 'http_session', None) or requests
        resp = transport.post(url, json=body, headers=headers, timeout=_request_budget_remaining())
        _notify_api('response', endpoint=endpoint, status=resp.status_code)
        check_cancelled()
        _request_budget_remaining()
        try:
            data = resp.json()
        except ValueError:
            data = None

        # 检查 HTTP 状态码
        if resp.status_code != 200:
            error_msg = data.get('message', '请求失败') if isinstance(data, dict) else '上游返回非 JSON 错误'
            
            # 429 Too Many Requests: 触发限流，记录警告
            if resp.status_code == 429:
                print(f'[Ozon API] 触发限流 429: {error_msg}')
            
            raise OzonAPIError(
                f'Ozon API 错误: {error_msg}',
                resp.status_code,
                retry_after=resp.headers.get('Retry-After'),
            )

        if not isinstance(data, dict):
            raise OzonAPIError('Ozon API 返回的数据格式无效')
        return data
    except requests.exceptions.Timeout:
        raise OzonAPIError('Ozon API 请求超时')
    except requests.exceptions.ConnectionError:
        raise OzonAPIError('无法连接 Ozon API 服务器')
    except requests.exceptions.RequestException as e:
        raise OzonAPIError(f'请求异常: {str(e)}')


def _cache_get(key, ttl=None):
    """读取缓存：优先内存缓存，回退文件缓存，支持 TTL"""
    # 1. 内存缓存
    mem_entry = _memory_cache.get(key)
    if mem_entry:
        if mem_entry['expire_at'] > time.time():
            return mem_entry['data']
        else:
            del _memory_cache[key]  # 过期清除

    # 2. 文件缓存
    path = os.path.join(CACHE_DIR, f'{key}.json')
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                entry = json.load(f)
            # 兼容旧格式（无 expire_at）
            if isinstance(entry, dict) and 'expire_at' in entry:
                if entry['expire_at'] > time.time():
                    # 回填内存缓存
                    _memory_cache[key] = entry
                    return entry['data']
                else:
                    # 文件缓存过期，删除
                    os.remove(path)
                    return None
            else:
                # 旧格式数据，直接返回（无 TTL 限制）
                _memory_cache[key] = {'data': entry, 'expire_at': time.time() + (ttl or 3600)}
                return entry
        except (json.JSONDecodeError, KeyError):
            return None
    return None


def _cache_set(key, data, ttl=None):
    """写入缓存：同时写内存和文件，支持 TTL"""
    expire_at = time.time() + (ttl or 3600)
    entry = {'data': data, 'expire_at': expire_at}

    # 写内存
    _memory_cache[key] = entry

    # 写文件
    path = os.path.join(CACHE_DIR, f'{key}.json')
    try:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(entry, f, ensure_ascii=False, indent=2)
    except Exception:
        pass  # 文件写入失败不影响功能


def _cache_get_with_language_alias(cache_key, language, ttl=None):
    """Reuse legacy DEFAULT and current RU cache files interchangeably."""
    cached = _cache_get(cache_key, ttl=ttl)
    if cached is not None:
        return cached
    aliases = {'RU': 'DEFAULT', 'DEFAULT': 'RU'}
    alias = aliases.get(str(language or '').upper())
    if not alias:
        return None
    token = f'_{language}'
    if cache_key.endswith(token):
        alias_key = cache_key[:-len(token)] + f'_{alias}'
    else:
        alias_key = cache_key.replace(f'_{language}_', f'_{alias}_', 1)
    cached = _cache_get(alias_key, ttl=ttl)
    if cached is not None:
        _cache_set(cache_key, cached, ttl=ttl)
        print(f'[Ozon缓存] 语言别名命中: {alias_key} -> {cache_key}')
    return cached


def get_category_tree(language='ZH_HANS', client_id=None, api_key=None, use_cache=True):
    """获取 Ozon 类目树（带内存+文件双级缓存，TTL 24小时）

    Ozon 类目树结构:
    - L1: description_category_id, category_name, children
    - L2: description_category_id, category_name, children
    - L3: type_id, type_name (叶子节点是 type)
    """
    cache_key = f'category_tree_{language}'
    ttl = CACHE_TTL['category_tree']
    if use_cache:
        cached = _cache_get(cache_key, ttl=ttl)
        if cached:
            return cached

    result = _call_ozon_api('/v1/description-category/tree', {
        'language': language,
    }, client_id, api_key)

    if result:
        _cache_set(cache_key, result, ttl=ttl)

    return result


def get_category_tree_bilingual(use_cache=True):
    """获取双语类目树，合并中文名和俄语名为 '中文（俄语）' 格式

    优先级：
    1. use_cache=True 时优先从数据库读取（完整映射库）
    2. 数据库无数据或 use_cache=False 时，从 Ozon API 拉取
    """
    # 优先从数据库读取（完整映射库，每月同步）
    if use_cache:
        try:
            from models.category import OzonCategory
            if OzonCategory.count() > 0:
                db_tree = OzonCategory.get_tree()
                if db_tree:
                    return db_tree
        except Exception as e:
            print(f'[类目树] 从数据库读取失败，回退到 API: {e}')

    # 从 Ozon API 拉取（用于同步或数据库为空时）
    zh_result = get_category_tree(language='ZH_HANS', use_cache=use_cache)
    ru_result = get_category_tree(language='DEFAULT', use_cache=use_cache)

    zh_tree = zh_result.get('result', []) if zh_result else []
    ru_tree = ru_result.get('result', []) if ru_result else []

    # 构建 L1/L2 的 ID -> name_ru 映射
    ru_l1_map = {l1['description_category_id']: l1 for l1 in ru_tree}

    def get_ru_l2_name(l1_id, l2_id):
        ru_l1 = ru_l1_map.get(l1_id)
        if not ru_l1:
            return ''
        for l2 in ru_l1.get('children', []):
            if l2['description_category_id'] == l2_id:
                return l2.get('category_name', '')
        return ''

    def get_ru_l3_name(l1_id, l2_id, l3_type_id):
        ru_l1 = ru_l1_map.get(l1_id)
        if not ru_l1:
            return ''
        for l2 in ru_l1.get('children', []):
            if l2['description_category_id'] == l2_id:
                for l3 in l2.get('children', []):
                    if l3.get('type_id') == l3_type_id:
                        return l3.get('type_name', '')
        return ''

    def merge_name(zh_name, ru_name):
        if ru_name and ru_name != zh_name:
            return f'{zh_name}（{ru_name}）'
        return zh_name

    merged_tree = []
    for l1 in zh_tree:
        l1_id = l1['description_category_id']
        ru_l1 = ru_l1_map.get(l1_id, {})
        ru_l1_name = ru_l1.get('category_name', '')

        merged_l1 = {
            'description_category_id': l1_id,
            'category_name': merge_name(l1['category_name'], ru_l1_name),
            'category_name_zh': l1['category_name'],
            'category_name_ru': ru_l1_name,
            'disabled': l1.get('disabled', False),
            'children': [],
        }

        for l2 in l1.get('children', []):
            l2_id = l2['description_category_id']
            ru_l2_name = get_ru_l2_name(l1_id, l2_id)

            merged_l2 = {
                'description_category_id': l2_id,
                'category_name': merge_name(l2['category_name'], ru_l2_name),
                'category_name_zh': l2['category_name'],
                'category_name_ru': ru_l2_name,
                'disabled': l2.get('disabled', False),
                'children': [],
            }

            for l3 in l2.get('children', []):
                l3_type_id = l3.get('type_id')
                ru_l3_name = get_ru_l3_name(l1_id, l2_id, l3_type_id) if l3_type_id else ''

                merged_l3 = {
                    'type_id': l3_type_id,
                    'type_name': merge_name(l3.get('type_name', ''), ru_l3_name),
                    'type_name_zh': l3.get('type_name', ''),
                    'type_name_ru': ru_l3_name,
                    'disabled': l3.get('disabled', False),
                    'children': [],
                }
                merged_l2['children'].append(merged_l3)

            merged_l1['children'].append(merged_l2)

        merged_tree.append(merged_l1)

    return merged_tree


def validate_description_category_id(desc_cat_id, tree=None):
    """验证 descriptionCategoryId 是否在 Ozon 类目树中有效

    采集器可能从页面 JSON 中提取到无效的 descriptionCategoryId（如内部导航 ID），
    本函数在类目树中查找该 ID，判断其是否为有效的 L2 类目。

    Args:
        desc_cat_id: 待验证的 description_category_id（字符串或整数）
        tree: Ozon 类目树（双语），如不提供则从缓存加载

    Returns:
        dict:
          - valid: bool 是否有效
          - l1_name: str L1 类目名
          - l2_name: str L2 类目名
          - description_category_id: int
          - l3_candidates: list 该 L2 下的 L3 候选列表
    """
    if not desc_cat_id:
        return {'valid': False, 'l3_candidates': []}

    try:
        target_id = int(desc_cat_id)
    except (ValueError, TypeError):
        return {'valid': False, 'l3_candidates': []}

    if tree is None:
        try:
            tree = get_category_tree_bilingual(use_cache=True)
        except OzonAPIError:
            return {'valid': False, 'l3_candidates': []}

    if not tree:
        return {'valid': False, 'l3_candidates': []}

    for l1 in tree:
        for l2 in (l1.get('children') or []):
            if l2.get('description_category_id') == target_id:
                # 找到 L2，收集其下所有 L3 候选
                l3_list = []
                for l3 in (l2.get('children') or []):
                    if l3.get('type_id'):
                        l3_list.append({
                            'description_category_id': target_id,
                            'type_id': l3.get('type_id'),
                            'label': f"{l1.get('category_name_zh', '')} / {l2.get('category_name_zh', '')} / {l3.get('type_name_zh', '')}",
                        })
                    if len(l3_list) >= 10:
                        break
                return {
                    'valid': True,
                    'l1_name': l1.get('category_name_zh', ''),
                    'l2_name': l2.get('category_name_zh', ''),
                    'description_category_id': target_id,
                    'l3_candidates': l3_list,
                }

    return {'valid': False, 'l3_candidates': []}


def validate_category_pair(desc_cat_id, type_id, tree=None):
    """Validate that type_id is an actual child of description_category_id."""
    try:
        target_desc_id = int(desc_cat_id)
        target_type_id = int(type_id)
    except (ValueError, TypeError):
        return {'valid': False, 'reason': '类目 ID 格式无效'}

    if tree is None:
        try:
            tree = get_category_tree_bilingual(use_cache=True)
        except OzonAPIError as exc:
            return {'valid': False, 'reason': f'类目树加载失败: {exc}'}

    for l1 in tree or []:
        for l2 in l1.get('children') or []:
            if int(l2.get('description_category_id') or 0) != target_desc_id:
                continue
            for l3 in l2.get('children') or []:
                if int(l3.get('type_id') or 0) == target_type_id:
                    label_parts = [
                        l1.get('category_name_zh') or l1.get('category_name'),
                        l2.get('category_name_zh') or l2.get('category_name'),
                        l3.get('type_name_zh') or l3.get('type_name'),
                    ]
                    return {
                        'valid': True,
                        'description_category_id': target_desc_id,
                        'type_id': target_type_id,
                        'label': ' / '.join(str(part) for part in label_parts if part),
                        'source': 'category_tree_pair',
                    }
            return {'valid': False, 'reason': 'typeId 不属于 descriptionCategoryId'}
    return {'valid': False, 'reason': 'descriptionCategoryId 不在当前 Ozon 类目树中'}


def match_category(source_category, source_platform='ozon', title='', description=''):
    """根据采集的原始分类名称，自动匹配 Ozon 类目树中的类目

    本函数为向后兼容入口，实际匹配逻辑已迁移至 services/category_matcher.py。
    新模块采用严格分层匹配策略（缓存→通用映射→语言感知精确匹配→关键词打分→AI 兜底），
    修复了原代码中 ru_no_match 短路导致中文源永远跳过关键词匹配的 BUG。

    多信号匹配（对齐妙手 ERP 做法）：
      - 主信号：source_category（采集的原始类目）
      - 辅助信号：title + description
      - 当 source_category 非空：层 1-4 用类目匹配，层 5 AI 用类目+标题+描述
      - 当 source_category 为空但 title/description 非空：直接走层 5 AI 多信号匹配
      - 当三者都为空：返回未匹配

    Args:
        source_category: 采集到的原始分类名称（如 "电子 > 手机 > 智能手机" 或 "服装/饰品"）
        source_platform: 来源平台（ozon/1688/taobao）
        title: 商品标题（多信号辅助，AI 匹配时使用）
        description: 商品描述（多信号辅助，AI 匹配时使用）

    Returns:
        匹配结果 dict，包含:
          - matched: bool 是否匹配成功
          - description_category_id: int Ozon 二级类目 ID
          - type_id: int Ozon 三级类型 ID
          - label: str 匹配到的类目面包屑路径
          - confidence: str 匹配置信度 (high/medium/low)
          - candidates: list 候选类目列表（最多5个）
          - _source: str 匹配来源标记
    """
    from services.category_matcher import match_category as _do_match
    return _do_match(source_category, source_platform, title, description=description)


def get_category_attributes(description_category_id, type_id, language='ZH_HANS',
                            client_id=None, api_key=None, refresh=False):
    """获取类目下的特征（属性）列表（带缓存，TTL 6小时）

    Args:
        description_category_id: Ozon 类目 ID
        type_id: Ozon 类型 ID
        language: 语言（ZH_HANS 中文, DEFAULT 俄语）
    """
    cache_key = f'attrs_{description_category_id}_{type_id}_{language}'
    ttl = CACHE_TTL['attributes']
    if not refresh:
        cached = _cache_get_with_language_alias(cache_key, language, ttl=ttl)
        if cached:
            return cached

    result = _call_ozon_api('/v1/description-category/attribute', {
        'description_category_id': description_category_id,
        'type_id': type_id,
        'language': language,
    }, client_id, api_key)

    if result:
        _cache_set(cache_key, result, ttl=ttl)

    return result


def get_attribute_values(description_category_id, type_id, attribute_id,
                         language='ZH_HANS', last_value_id=0, limit=100,
                         client_id=None, api_key=None):
    """获取属性的可选值（字典值，带缓存，TTL 24小时）

    自动分页拉取全量字典值并缓存。
    """
    cache_key = f'attr_vals_{description_category_id}_{type_id}_{attribute_id}_{language}'
    ttl = CACHE_TTL['attribute_values']

    # 非首页请求不使用缓存（分页场景）
    if last_value_id == 0:
        cached = _cache_get_with_language_alias(cache_key, language, ttl=ttl)
        if cached:
            return cached

    result = _call_ozon_api('/v1/description-category/attribute/values', {
        'description_category_id': description_category_id,
        'type_id': type_id,
        'attribute_id': attribute_id,
        'language': language,
        'last_value_id': last_value_id,
        'limit': limit,
    }, client_id, api_key)

    # 首页请求缓存全量结果
    if result and last_value_id == 0:
        _cache_set(cache_key, result, ttl=ttl)

    return result


def search_attribute_values(description_category_id, type_id, attribute_id, query,
                            language='ZH_HANS', limit=50, client_id=None, api_key=None):
    """搜索属性字典值（适用于品牌等大字典，不需要全量加载）

    使用 Ozon 的 values/search 接口及 value 参数，避免全量遍历大字典。
    缓存 1 小时。
    """
    cache_key = f'attr_vals_search_v2_{description_category_id}_{type_id}_{attribute_id}_{language}_{query}'
    cached = _cache_get_with_language_alias(cache_key, language, ttl=3600)
    if cached:
        return cached

    result = _call_ozon_api('/v1/description-category/attribute/values/search', {
        'description_category_id': description_category_id,
        'type_id': type_id,
        'attribute_id': attribute_id,
        'value': query,
        'limit': min(100, max(1, int(limit))),
    }, client_id, api_key)

    _cache_set(cache_key, result, ttl=3600)
    return result


def get_attribute_values_full(description_category_id, type_id, attribute_id,
                               language='ZH_HANS', client_id=None, api_key=None, refresh=False):
    """获取属性的全量字典值（自动翻页，带缓存）

    对于大字典（如颜色、品牌），自动翻页拉取全部值。
    """
    cache_key = f'attr_vals_full_{description_category_id}_{type_id}_{attribute_id}_{language}'
    ttl = CACHE_TTL['attribute_values']
    cached = None if refresh else _cache_get_with_language_alias(cache_key, language, ttl=ttl)
    # 旧缓存没有经过完整性校验，不能继续当作全量结果使用。
    if (isinstance(cached, dict) and cached.get('complete') is True
            and cached.get('has_next') is False
            and isinstance(cached.get('result'), list)
            and cached.get('total') == len(cached['result'])):
        return cached

    all_values = []
    last_value_id = 0
    limit = 2000
    seen_cursors = {0}
    seen_ids = set()

    while True:
        result = _call_ozon_api('/v1/description-category/attribute/values', {
            'description_category_id': description_category_id,
            'type_id': type_id,
            'attribute_id': attribute_id,
            'language': language,
            'last_value_id': last_value_id,
            'limit': limit,
        }, client_id, api_key)

        if (not isinstance(result, dict) or not isinstance(result.get('result'), list)
                or not isinstance(result.get('has_next'), bool)):
            raise OzonAPIError('字典分页响应不完整，请重试同步')
        values = result['result']
        for value in values:
            if not isinstance(value, dict) or not value.get('id') or value['id'] in seen_ids:
                raise OzonAPIError('字典分页出现无效或重复的值，请重试同步')
            seen_ids.add(value['id'])
        all_values.extend(values)

        if not result['has_next']:
            break

        if not values or values[-1]['id'] in seen_cursors:
            raise OzonAPIError('字典分页未完成，分页游标未前进，请重试同步')
        last_value_id = values[-1]['id']
        seen_cursors.add(last_value_id)

    full_result = {'result': all_values, 'has_next': False, 'total': len(all_values), 'complete': True}
    _cache_set(cache_key, full_result, ttl=ttl)

    return full_result


def import_products(items, client_id=None, api_key=None):
    """创建/更新商品（发布到 Ozon）

    Args:
        items: 商品列表，每个元素为 Ozon /v3/product/import 要求的 item 格式

    Returns:
        dict: { "result": { "task_id": 12345, "items": [...] } }
    """
    # 下划线开头的键是 ERP 内部诊断字段，不能发给 Ozon
    clean_items = []
    for item in items or []:
        if isinstance(item, dict):
            clean_items.append({key: value for key, value in item.items() if not str(key).startswith('_')})
        else:
            clean_items.append(item)
    return _call_ozon_api('/v3/product/import', {
        'items': clean_items,
    }, client_id, api_key)


def get_import_info(task_id, client_id=None, api_key=None):
    """查询商品发布任务状态

    Args:
        task_id: import_products 返回的 task_id

    Returns:
        dict: { "result": { "items": [{ "status": "imported", ... }] } }
    """
    return _call_ozon_api('/v1/product/import/info', {
        'task_id': task_id,
    }, client_id, api_key)


def update_prices(prices_items, client_id=None, api_key=None):
    """按货号更新售价，保留旧发布模块的嵌套参数兼容。"""
    prices = []
    for entry in prices_items:
        item = dict(entry)
        if isinstance(item.get('price'), dict):
            item.update(item.pop('price'))
        prices.append(item)
    return _call_ozon_api('/v1/product/import/prices', {'prices': prices}, client_id, api_key)


def read_offer_price(offer_id, client_id, api_key, *, distinguish_missing=False):
    data = _call_ozon_api('/v5/product/info/prices', {
        'filter': {'offer_id': [str(offer_id)], 'visibility': 'ALL'}, 'limit': 1,
    }, client_id, api_key)
    if distinguish_missing and data.get('items') == [] and data.get('total') == 0:
        return None
    for row in data.get('items') or []:
        if isinstance(row, dict) and str(row.get('offer_id')) == str(offer_id):
            return row.get('price') or {}
    return {}


# ========== 仓库与库存（FBS 库存必须指定 warehouse_id）==========

_WAREHOUSE_CACHE = {}  # client_id -> {'expire_at': ts, 'warehouses': [...]}
_WAREHOUSE_CACHE_TTL = 600  # 10 分钟


def get_warehouses(client_id=None, api_key=None, force=False):
    """获取店铺仓库列表（POST /v2/warehouse/list，带 10 分钟缓存）

    Returns:
        list: [{'warehouse_id': 1020005008163400, 'name': 'cel-陆运(5-30天）', ...}, ...]
    """
    if not client_id or not api_key:
        client_id, api_key = _get_store_credentials()
    if not client_id or not api_key:
        raise OzonAPIError('未配置 Ozon API 凭证，请先在店铺管理中添加 API Key', 401)

    cache_key = str(client_id)
    cached = _WAREHOUSE_CACHE.get(cache_key)
    if not force and cached and cached['expire_at'] > time.time():
        return cached['warehouses']

    # 注意：/v1/warehouse/list 已被 Ozon 下线（返回 “obsolete method cannot be used”），只能用 v2
    result = _call_ozon_api('/v2/warehouse/list', {}, client_id, api_key)
    warehouses = result.get('warehouses') or []
    _WAREHOUSE_CACHE[cache_key] = {
        'expire_at': time.time() + _WAREHOUSE_CACHE_TTL,
        'warehouses': warehouses,
    }
    return warehouses


def resolve_warehouse_id(client_id=None, api_key=None):
    """确定库存要写到哪个仓库

    Ozon 的 /v2/products/stocks 必须带 warehouse_id（少了直接 400），
    这就是“填了库存但没同步到 Ozon”的根因之一。

    优先级：环境变量 OZON_WAREHOUSE_ID > 店铺第一个仓库
    账号下有多个仓库时，请用 OZON_WAREHOUSE_ID 指定，否则会把库存全堆到第一个仓库。
    """
    override = (os.environ.get('OZON_WAREHOUSE_ID') or '').strip()
    if override.isdigit():
        return int(override)

    try:
        warehouses = get_warehouses(client_id=client_id, api_key=api_key)
    except OzonAPIError as e:
        raise OzonAPIError(f'无法获取 Ozon 仓库列表（推送库存必须知道仓库）：{e.message}', e.status_code)

    warehouse_ids = []
    for warehouse in warehouses:
        warehouse_id = warehouse.get('warehouse_id') if isinstance(warehouse, dict) else None
        if warehouse_id:
            warehouse_ids.append(int(warehouse_id))

    if not warehouse_ids:
        raise OzonAPIError(
            'Ozon 账号下没有可用仓库，无法推送库存；请在 Ozon 后台创建 FBS 仓库或在 .env 里配置 OZON_WAREHOUSE_ID',
            400,
        )

    if len(warehouse_ids) > 1:
        names = ', '.join(str(w.get('name') or w.get('warehouse_id')) for w in warehouses if isinstance(w, dict))
        print(f'[Ozon 库存] 账号下有 {len(warehouse_ids)} 个仓库（{names}），'
              f'默认用第一个 {warehouse_ids[0]}；如需指定请在 .env 配置 OZON_WAREHOUSE_ID', flush=True)

    return warehouse_ids[0]


def _normalize_stock_item(raw_item, warehouse_id):
    """把各种写法的库存条目统一成 /v2/products/stocks 需要的结构

    入参兼容：
      {'offer_id': 'X', 'stock': 10}
      {'offer_id': 'X', 'stock': {'present': 10, 'reserved': 0}}
      {'offer_id': 'X', 'product_id': 123, 'stock': 10, 'warehouse_id': 456}
    """
    if not isinstance(raw_item, dict):
        raise OzonAPIError(f'库存条目格式不正确: {raw_item!r}', 400)

    offer_id = raw_item.get('offer_id') or raw_item.get('offerId')
    product_id = raw_item.get('product_id') or raw_item.get('productId')
    if not offer_id and not product_id:
        raise OzonAPIError('库存条目缺少 offer_id / product_id', 400)

    raw_stock = raw_item.get('stock')
    if isinstance(raw_stock, dict):
        raw_stock = raw_stock.get('present', raw_stock.get('stock', 0))
    try:
        stock_value = int(raw_stock or 0)
    except (TypeError, ValueError):
        raise OzonAPIError(f'库存数量必须是整数（offer_id={offer_id}）: {raw_stock!r}', 400)
    if stock_value < 0:
        raise OzonAPIError(f'库存数量不能为负数（offer_id={offer_id}）: {stock_value}', 400)

    item = {
        'stock': stock_value,
        'warehouse_id': int(raw_item.get('warehouse_id') or warehouse_id),
    }
    if offer_id:
        item['offer_id'] = str(offer_id)
    if product_id:
        item['product_id'] = int(product_id)
    return item


def get_product_stocks(offer_ids=None, product_ids=None, client_id=None, api_key=None):
    """读取商品在 Ozon 各仓库的实际库存（POST /v4/product/info/stocks）

    Returns:
        dict: {offer_id: {'present': 总库存, 'warehouses': [{'warehouse_id':.., 'present':..}]}}
    """
    offer_ids = [str(x) for x in (offer_ids or []) if x]
    product_ids = [str(x) for x in (product_ids or []) if x]
    if not offer_ids and not product_ids:
        return {}

    body = {'filter': {}, 'limit': 1000}
    if offer_ids:
        body['filter']['offer_id'] = offer_ids
    if product_ids:
        body['filter']['product_id'] = product_ids

    result = _call_ozon_api('/v4/product/info/stocks', body, client_id, api_key)
    summary = {}
    for item in result.get('items') or []:
        if not isinstance(item, dict):
            continue
        offer_id = str(item.get('offer_id') or item.get('product_id') or '')
        if not offer_id:
            continue
        rows = [row for row in (item.get('stocks') or []) if isinstance(row, dict)]
        summary[offer_id] = {
            'present': sum(int(row.get('present') or 0) for row in rows),
            'warehouses': [
                {'warehouse_id': row.get('warehouse_id'), 'present': int(row.get('present') or 0)}
                for row in rows
            ],
        }
    return summary


def update_stocks(stocks_items, client_id=None, api_key=None, verify_readback=True):
    """更新已发布商品的库存（POST /v2/products/stocks，不重新发布商品）

    Ozon 建品的 /v3/product/import 不接受库存字段，库存必须用这个接口单独推，
    而且必须带 warehouse_id（仓库 ID）。

    Args:
        stocks_items: 库存更新列表，支持：
            {'offer_id': 'SKU编码', 'stock': 100}
            {'offer_id': 'SKU编码', 'stock': {'present': 100, 'reserved': 0}}
        单次最多 100 条，内部自动分批。
        verify_readback: 默认回读总库存；调用方自行校验分仓库存时传 False，避免重复请求。

    Returns:
        dict: {'stocks': [...Ozon 返回], 'errors': [...失败原因]}
    """
    if not stocks_items:
        return {'stocks': [], 'errors': []}

    if not client_id or not api_key:
        client_id, api_key = _get_store_credentials()

    needs_warehouse = any(
        not (isinstance(item, dict) and (item.get('warehouse_id') or item.get('warehouseId')))
        for item in stocks_items
    )
    warehouse_id = resolve_warehouse_id(client_id=client_id, api_key=api_key) if needs_warehouse else None

    normalized = [_normalize_stock_item(item, warehouse_id) for item in stocks_items]

    merged = {'stocks': [], 'errors': [], 'verified': {}}
    for start in range(0, len(normalized), 100):
        chunk = normalized[start:start + 100]
        result = _call_ozon_api('/v2/products/stocks', {'stocks': chunk}, client_id, api_key)
        # Ozon returns per-SKU acknowledgements in result; keep compatibility
        # with callers and older adapters exposing the same rows as stocks.
        acknowledgements = result.get('result')
        if not isinstance(acknowledgements, list):
            acknowledgements = result.get('stocks') or []
        merged['stocks'].extend(acknowledgements)
        for row in acknowledgements:
            if isinstance(row, dict) and row.get('errors'):
                merged['errors'].append(f"{row.get('offer_id') or row.get('product_id')}: "
                                        f"{json.dumps(row['errors'], ensure_ascii=False)}")
            elif isinstance(row, dict) and row.get('updated') is False:
                merged['errors'].append(f"{row.get('offer_id') or row.get('product_id')}: Ozon 未接受库存修改")

    if verify_readback and merged['errors'] and len(merged['errors']) >= len(normalized):
        raise OzonAPIError('库存推送失败: ' + '; '.join(merged['errors'])[:500], 400)

    # 回读校验：Ozon 对不存在的 offer_id 会返回 200 但什么都不改，
    # 不回读就会出现“提示成功、实际没同步”的假象。
    pushed_offers = [item['offer_id'] for item in normalized if item.get('offer_id')]
    if pushed_offers and verify_readback:
        try:
            actual = get_product_stocks(offer_ids=pushed_offers, client_id=client_id, api_key=api_key)
        except Exception as e:  # 回读失败不影响推送结果
            print(f'[Ozon 库存] 回读失败: {e}', flush=True)
            actual = {}
        merged['verified'] = actual
        for item in normalized:
            offer_id = item.get('offer_id')
            if not offer_id:
                continue
            present = (actual.get(str(offer_id)) or {}).get('present')
            if present is None:
                merged['errors'].append(f'{offer_id}: Ozon 上查不到该货号（offer_id），库存未生效')
            elif int(item.get('stock') or 0) > 0 and present <= 0:
                merged['errors'].append(
                    f'{offer_id}: 已提交库存 {item["stock"]}，但 Ozon 回读仍为 0（仓库已关闭或货号不匹配）'
                )

    return merged


# ========== 在线商品同步（拉取店铺商品列表 + 详情）==========

def list_products(status_filter=None, last_id='', limit=100, client_id=None, api_key=None):
    """获取店铺商品列表（仅返回 product_id 和 offer_id，需再调 get_product_info_list 取详情）

    通过 /v3/product/list 接口分页拉取店铺全部商品的 ID 列表。
    注意：Ozon 已下线 /v2/product/list（返回 404），v3 的 filter 字段为必填。

    Args:
        status_filter: 可选状态过滤，Ozon 原始状态值：
            '' (全部) / 'pending' / 'processing' / 'active' / 'not_processed' / 'imported' / 'validation' / 'failed' / 'rejected'
        last_id: 分页游标，首次传 ''，后续传上一次返回的 result.last_id
        limit: 单页数量（1-1000），默认 100
        client_id: 可选，店铺 Client-Id
        api_key: 可选，店铺 API-Key

    Returns:
        dict: { "result": { "items": [{"product_id": 123, "offer_id": "SKU"}, ...], "last_id": "", "total": 100 } }
    """
    body = {
        'limit': min(max(int(limit), 1), 1000),
        'last_id': last_id or '',
    }
    # v3 的 filter 为必填字段：有 status_filter 时按状态过滤，否则取全部
    if status_filter:
        visibility = {
            'active': 'IN_SALE', 'onsale': 'IN_SALE', 'ready': 'READY_TO_SUPPLY',
            'pending': 'NOT_MODERATED', 'processing': 'NOT_MODERATED', 'reviewing': 'NOT_MODERATED',
            'failed': 'STATE_FAILED', 'rejected': 'STATE_FAILED', 'offline': 'REMOVED_FROM_SALE',
        }.get(str(status_filter).lower(), str(status_filter).upper())
        body['filter'] = {'visibility': visibility}
    else:
        body['filter'] = {'visibility': 'ALL'}
    return _call_ozon_api('/v3/product/list', body, client_id, api_key)


def get_product_info_list(product_ids, client_id=None, api_key=None):
    """批量获取商品详情（最多 100 个/次）

    通过 /v3/product/info/list 接口查询商品详情，包含标题、图片、状态、价格、库存等。

    Args:
        product_ids: Ozon 商品 ID 列表（数字或字符串，最多 100 个）
        client_id: 可选，店铺 Client-Id
        api_key: 可选，店铺 API-Key

    Returns:
        list: 商品详情列表，每个元素结构：
            {
                "id": 123, "offer_id": "SKU", "name": "标题",
                "primary_image": "图片URL", "status": "active",
                "price": {"price": "999.00", "old_price": "1299.00", "marketing_price": "..."},
                "stocks": [{"present": 100, "reserved": 0, "type": "fbo"}],
                "sources": [{"source": "ozon", "count": 50}],  # 销量来源
                "category_id": 12345,
                ...
            }
    """
    # 转为 int 列表，去重，限 100 个
    ids = []
    seen = set()
    for pid in product_ids:
        try:
            pid_int = int(pid)
            if pid_int not in seen:
                seen.add(pid_int)
                ids.append(pid_int)
        except (ValueError, TypeError):
            continue
        if len(ids) >= 100:
            break

    if not ids:
        return []

    result = _call_ozon_api('/v3/product/info/list', {
        'product_id': ids,
    }, client_id, api_key)

    # v3 返回 {"items": [...]}（注意：不是 {"result": [...]}）
    return (result.get('items') or result.get('result') or [])


def get_product_info(product_id=None, offer_id=None, client_id=None, api_key=None):
    """获取单个商品详情（通过 product_id 或 offer_id）

    Args:
        product_id: Ozon 商品 ID（数字）
        offer_id: 卖家 SKU（字符串）
        两者传其一即可。

    Returns:
        dict: 商品详情（结构同 get_product_info_list 返回的单个元素）
    """
    body = {}
    if product_id:
        try:
            body['product_id'] = int(product_id)
        except (ValueError, TypeError):
            pass
    if offer_id:
        body['offer_id'] = str(offer_id)
    if not body:
        raise OzonAPIError('必须提供 product_id 或 offer_id 之一')

    # /v3/product/info 已下线；单品查询统一复用仍可用的 list 接口。
    if body.get('product_id'):
        rows = get_product_info_list([body['product_id']], client_id, api_key)
        return rows[0] if rows else {}
    result = _call_ozon_api('/v3/product/info/list', {
        'offer_id': [body['offer_id']],
    }, client_id, api_key)
    rows = result.get('items') or []
    return rows[0] if rows else {}


def get_product_attributes(product_id, client_id=None, api_key=None):
    """读取已发布商品的完整属性，供在线商品反向编辑回填。"""
    result = _call_ozon_api('/v4/product/info/attributes', {
        'filter': {'product_id': [str(product_id)]},
        'limit': 100,
        'last_id': '',
    }, client_id, api_key)
    rows = result.get('result') or result.get('items') or []
    if isinstance(rows, dict):
        return rows.get('items', []) or []
    return rows if isinstance(rows, list) else []


def get_product_description(product_id, client_id=None, api_key=None):
    """读取 Ozon 商品描述；部分旧商品可能不返回富内容字段。"""
    result = _call_ozon_api('/v1/product/info/description', {
        'product_id': int(product_id),
    }, client_id, api_key)
    return result.get('result', {}) or {}


def get_product_content_ratings(skus, client_id=None, api_key=None):
    """按 Ozon SKU 批量读取内容评分。未计算评分的商品可能不会返回。"""
    normalized = []
    for sku in skus or []:
        try:
            normalized.append(int(sku))
        except (TypeError, ValueError):
            continue
    if not normalized:
        return []
    data = _call_ozon_api('/v1/product/rating-by-sku', {
        'skus': normalized[:100],
    }, client_id, api_key)
    result = data.get('result', data)
    if isinstance(result, dict):
        return result.get('products') or result.get('items') or result.get('ratings') or []
    return result if isinstance(result, list) else []


# Ozon 原始状态 → 前端展示状态映射
OZON_STATUS_TO_FRONTEND = {
    'pending': 'reviewing',         # 待审核
    'validation': 'reviewing',      # 校验中
    'imported': 'ready',            # 已导入，待上架
    'processing': 'reviewing',      # 处理中
    'active': 'onsale',             # 在售
    'not_processed': 'ready',       # 待处理（未上架）
    'failed': 'rejected',           # 失败
    'rejected': 'rejected',         # 审核不通过
    'visible': 'onsale',
    'in_sale': 'onsale',
    'ready_to_supply': 'ready',
    'to_supply': 'ready',
    'moderated': 'ready',
    'not_moderated': 'reviewing',
    'validation_state_pending': 'reviewing',
    'validation_state_fail': 'rejected',
    'state_failed': 'rejected',
    'moderation_block': 'rejected',
    'disabled': 'offline',
    'invisible': 'offline',
    'empty_stock': 'offline',
    'removed_from_sale': 'offline',
    'banned': 'offline',
    'quarantine': 'offline',
    'archived': 'archived',
}


def map_ozon_status_to_frontend(ozon_status):
    """将 Ozon 原始状态映射为前端 6 种展示状态"""
    if not ozon_status:
        return 'reviewing'
    return OZON_STATUS_TO_FRONTEND.get(str(ozon_status).strip().lower(), 'reviewing')


def resolve_ozon_product_status(info):
    """Read actual v3 moderation/visibility fields before legacy status flags."""
    statuses = info.get('statuses') if isinstance(info.get('statuses'), dict) else {}
    raw = info.get('status') or info.get('visibility') or ''
    if isinstance(raw, dict):
        raw = raw.get('state') or raw.get('status') or raw.get('name') or ''
    state = str(statuses.get('status') or raw or '').strip().lower()
    name = str(statuses.get('status_name') or '').strip()
    label = name.lower()
    moderation = str(statuses.get('moderate_status') or '').lower()
    validation = str(statuses.get('validation_status') or '').lower()
    status_failed = statuses.get('status_failed') not in (None, '', False, 'false', '0', 0)
    if info.get('is_archived') or info.get('archived') or info.get('is_autoarchived') or 'архив' in label:
        return 'archived', name or 'archived'
    # status_failed names the failed import stage, even when moderation is approved.
    # An unsuccessful edit to an existing product is distinct from moderation rejection.
    if (status_failed and moderation == 'approved' and validation == 'success'
            and (statuses.get('is_created') is True or 'не обновлен' in str(statuses.get('status_description') or '').lower())):
        return 'update_failed', name or state or 'update_failed'
    if (moderation in ('declined', 'rejected', 'failed', 'blocked') or validation in ('failed', 'fail', 'error')
            or status_failed or state in ('failed', 'rejected', 'state_failed', 'moderation_block')
            or any(word in label for word in ('не прош', 'отклон', 'заблок'))):
        return 'rejected', name or state or moderation or validation or 'failed'
    if (moderation in ('pending', 'checking', 'in_moderation', 'moderation') or validation in ('pending', 'checking', 'in_progress')
            or state in ('pending', 'validation', 'processing', 'not_moderated', 'validation_state_pending')
            or any(word in label for word in ('на модерации', 'на проверке', 'проверяется', 'обрабатывается'))):
        return 'reviewing', name or state or moderation or validation
    if any(word in label for word in ('снят с продажи', 'не продается', 'не продаётся', 'нет в продаже')):
        return 'offline', name
    if 'готов к продаже' in label or 'готов к поставке' in label:
        return 'ready', name
    if 'продается' in label or 'продаётся' in label:
        return 'onsale', name
    if state in OZON_STATUS_TO_FRONTEND:
        return map_ozon_status_to_frontend(state), name or state
    visibility = info.get('visibility_details') if isinstance(info.get('visibility_details'), dict) else {}
    visible_state = str(visibility.get('state') or '').lower()
    if visible_state in OZON_STATUS_TO_FRONTEND:
        return map_ozon_status_to_frontend(visible_state), name or visible_state
    if info.get('is_fbo_visible') or info.get('is_fbs_visible'):
        return 'onsale', name or 'visible'
    if info.get('errors') and not statuses:
        return 'rejected', 'failed'
    if moderation == 'approved' and validation == 'success':
        return 'ready', name or state or 'moderated'
    return 'unknown', name or state or 'unknown'
