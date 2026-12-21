# Modified by Yun-ERP maintainers for the local, authenticated community edition.
"""用户认证相关 API 路由

安全说明：
- 密码走 PBKDF2-HMAC-SHA256（utils/security.py），登录必须校验密码哈希；
- 账库中没有任何账户时，仅允许用 admin 账号完成首次初始化（此后必须走密码校验），
  避免「任意用户名 + 任意密码」抢注管理员；
- token 为服务端随机串（secrets.token_urlsafe），存在进程内存中，重启失效。

管理端使用进程内会话，扩展使用独立且限定路由的配对令牌。
"""
import re
import secrets
from urllib.parse import urlsplit
import time

from flask import Blueprint, request, current_app

from config import Config
from models.account import Account
from utils.response import success_response, error_response, handle_errors

auth_bp = Blueprint('auth', __name__)

# 首次初始化只允许这个用户名，防止任意人抢注管理员
BOOTSTRAP_USERNAME = 'admin'

# 简易 Token 存储（进程内；重启失效。生产环境应改用 JWT + Redis/DB）
_token_store = {}

# 对外暴露的用户字段白名单（绝不返回 password_hash 等敏感列）
_USER_PUBLIC_FIELDS = ('id', 'username', 'nickname', 'role', 'status')


def _public_user(account):
    """把账户行裁剪成可安全返回给前端的字段"""
    if not account:
        return None
    return {key: account.get(key) for key in _USER_PUBLIC_FIELDS if key in account}


def _issue_token(account, scope="web"):
    """生成并登记会话 token"""
    for key, info in list(_token_store.items()):
        if info['expiresAt'] <= time.time():
            _token_store.pop(key, None)
    token = secrets.token_urlsafe(32)
    _token_store[token] = {
        'scope': scope,
        'userId': account.get('id'),
        'username': account.get('username'),
        'expiresAt': time.time() + Config.TOKEN_EXPIRE_HOURS * 3600,
    }
    return token



_EXTENSION_PATH = re.compile(
    r'/api/(?:config/pricing|pricing/(?:calculate|profit)|categories|shops/lists|'
    r'products/(?:collect|favorite/toggle)|publish(?:/[\w-]+/status)?|'
    r'ozon/sku_data(?:/batch_get)?|selection/rules(?:/[\w-]+(?:/toggle)?)?|'
    r'watermark/templates|exchange_rate)'
)
_LOCAL = {'127.0.0.1', 'localhost', '::1'}


def _cookie():
    return 'yun_session_' + str(current_app.config['PORT'])


def _token():
    auth = request.headers.get('Authorization', '')
    if auth.startswith('Bearer '):
        return auth[7:].strip()
    return request.headers.get('X-API-Token', '').strip() or request.cookies.get(_cookie(), '')


def _session():
    token = _token()
    info = _token_store.get(token)
    if info and info['expiresAt'] > time.time():
        user = Account.find_by_id(info['userId'])
        if user and user.get('status') == 'active' and user.get('role') == 'admin':
            return user, info['scope']
    _token_store.pop(token, None)
    return None, None


def guard_request(patterns, demo):
    """所有业务路由统一校验，第三方页面不能借用管理端会话。"""
    local_host = re.fullmatch(r'(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?', request.host)
    if request.remote_addr not in _LOCAL or not local_host:
        return error_response('仅允许本机访问', 403)
    origin = request.headers.get('Origin')
    if origin and not any(p.fullmatch(origin) for p in patterns):
        return error_response('不允许的请求来源', 403)
    if request.method == 'OPTIONS':
        return None
    path = request.path
    if not path.startswith(('/api/', '/uploads/')) or path == '/api/health':
        return None
    extension_origin = origin and urlsplit(origin).hostname not in _LOCAL
    if origin and not extension_origin and origin != request.host_url.rstrip('/'):
        # 允许本机 Vite 通过代理开发，阻止其他本地页面借用 Cookie。
        if origin not in ('http://127.0.0.1:5173', 'http://localhost:5173'):
            return error_response('请从当前管理端地址访问', 403)
    if not extension_origin and path in ('/api/auth/login', '/api/user/info'):
        return None
    if extension_origin and not request.headers.get('X-API-Token'):
        return error_response('请在扩展选项中配对', 403)
    user, scope = _session()
    if not user:
        return error_response('请登录或重新配对扩展', 401)
    if extension_origin and scope != 'extension':
        return error_response('请使用扩展配对码', 403)
    if scope == 'extension' and (
        not _EXTENSION_PATH.fullmatch(path) or
        (path == '/api/exchange_rate' and request.method != 'GET')
    ):
        return error_response('扩展无此权限', 403)
    if demo and path != '/api/auth/logout':
        if request.method not in ('GET', 'HEAD') or not re.fullmatch(
            r'/api/(?:dashboard/stats|products(?:/[\w-]+)?|stores|notices|config/pricing|'
            r'exchange_rate|categories|publish-records(?:/stats)?|rich_content/editor|'
            r'warehouses|online-products(?:/stats)?)', path
        ):
            return error_response('演示模式仅供浏览，不执行此操作', 403)
    return None


@auth_bp.route('/auth/login', methods=['POST'])
@handle_errors
def login():
    """用户登录（首次登录时用于初始化管理员账户）"""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return error_response('请使用 JSON 提交登录信息', 400)
    username = str(data.get('username') or '').strip()
    password = str(data.get('password') or '')

    if not username or not password:
        return error_response("用户名和密码不能为空", 400)

    is_bootstrap = not Account.find_all()

    if is_bootstrap:
        # 首次初始化：库中无账户时创建管理员（此后必须用密码登录）
        # 固定用户名 admin：避免任意人用任意用户名抢注管理员
        if username != BOOTSTRAP_USERNAME:
            return error_response(
                f"系统尚未初始化，请使用 {BOOTSTRAP_USERNAME} 账号完成首次设置", 401)
        if len(password) < 8:
            return error_response("首次设置的管理员密码至少 8 个字符", 400)
        user = Account.create(username, password, nickname=username, role='admin')
        if not user:
            return error_response("初始化管理员账户失败", 500)
        print(f'[安全] 首次初始化管理员账户: {username}')
    else:
        user = Account.verify_password(username, password)
        if not user:
            return error_response("用户名或密码错误", 401)

    if user.get('role') != 'admin':
        return error_response('需要管理员账号', 403)
    token = _issue_token(user)
    response, code = success_response(data={
        'user': _public_user(user), 'isFirstSetup': is_bootstrap, 'token': token,
    }, msg='登录成功')
    response.set_cookie(_cookie(), token, httponly=True, samesite='Strict',
                        secure=request.is_secure, path='/')
    return response, code


@auth_bp.get('/user/info')
def get_user_info():
    user, scope = _session()
    return success_response(data={
        'user': _public_user(user) if scope == 'web' else None,
        'isLoggedIn': scope == 'web',
        'needsSetup': not user and not Account.find_all(),
        'demo': current_app.config['DEMO_MODE'],
    })


@auth_bp.post('/auth/extension')
def extension_token():
    user, scope = _session()
    if scope != 'web':
        return error_response('需要管理员登录', 401)
    _revoke_extensions(user['id'])
    return success_response({'token': _issue_token(user, 'extension')})


def _revoke_extensions(user_id):
    for key, info in list(_token_store.items()):
        if info['userId'] == user_id and info['scope'] == 'extension':
            _token_store.pop(key, None)


@auth_bp.post('/auth/logout')
def logout():
    info = _token_store.pop(_token(), None)
    if info:
        _revoke_extensions(info['userId'])
    response, code = success_response(msg='已退出登录')
    response.delete_cookie(_cookie(), path='/')
    return response, code
