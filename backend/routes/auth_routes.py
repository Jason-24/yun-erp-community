# Modified by Yun-ERP maintainers for the local, authenticated community edition.
"""用户认证相关 API 路由

安全说明：
- 密码走 PBKDF2-HMAC-SHA256（utils/security.py），登录必须校验密码哈希；
- 账库中没有任何账户时，仅允许用 admin 账号完成首次初始化（此后必须走密码校验），
  避免「任意用户名 + 任意密码」抢注管理员；
- token 为服务端随机串（secrets.token_urlsafe），存在进程内存中，重启失效。

管理端按本地账号角色授权，扩展使用独立且限定路由的配对令牌。
"""
from functools import wraps
import json
import re
import secrets
import sqlite3
from threading import RLock
from urllib.parse import urlsplit
import time

from flask import Blueprint, request, current_app, g

from config import Config
from models.account import Account
from models import roles
from db import execute, query
from routes.access_policy import CATALOG, REQUIRES, ROLES, allows, permissions_for
from utils.store_scope import enforce_stores
from utils.response import success_response, error_response, handle_errors
from utils.security import verify_password

auth_bp = Blueprint('auth', __name__)

# 首次初始化只允许这个用户名，防止任意人抢注管理员
BOOTSTRAP_USERNAME = 'admin'
_LOCAL = {'127.0.0.1', 'localhost', '::1'}

# 进程内会话，重启失效。
_token_store = {}
_auth_lock = RLock()

# 对外暴露的用户字段白名单（绝不返回 password_hash 等敏感列）
_USER_PUBLIC_FIELDS = ('id', 'username', 'nickname', 'role', 'status', 'last_login_at')


def _auth_write(handler):
    """串行化登录、凭证签发和账号变更，等待期间被撤权的会话不能继续操作。"""
    @wraps(handler)
    def wrapped(*args, **kwargs):
        with _auth_lock:
            if request.endpoint != 'auth.login' and _token_store.get(_token(), {}).get('expiresAt', 0) <= time.time():
                return error_response('会话已过期，请重新登录', 401)
            return handler(*args, **kwargs)
    return wrapped


def _public_user(account):
    """把账户行裁剪成可安全返回给前端的字段"""
    if not account:
        return None
    fields = {key: account.get(key) for key in _USER_PUBLIC_FIELDS if key in account}
    fields.update(role=roles.role_key(account), roleName=roles.describe_role(account)[0],
                  storeIds=json.loads(account.get('store_ids') or 'null'))
    return fields


def _permissions(user, demo):
    return permissions_for(user['role'], demo, roles.describe_role(user)[1])


def _issue_token(account, scope="web"):
    """生成并登记会话 token"""
    for key, info in list(_token_store.items()):
        if info['expiresAt'] <= time.time():
            _token_store.pop(key, None)
    token = secrets.token_urlsafe(32)
    _token_store[token] = {
        'scope': scope,
        'userId': account.get('id'),
        'role': roles.role_key(account),
        'expiresAt': time.time() + Config.TOKEN_EXPIRE_HOURS * 3600,
    }
    return token


def _cookie():
    return 'yun_session_' + str(current_app.config['PORT'])


def _token():
    auth = request.headers.get('Authorization', '')
    if auth.startswith('Bearer '):
        return auth[7:].strip()
    return request.headers.get('X-API-Token', '').strip() or request.cookies.get(_cookie(), '')


def _session():
    token = _token()
    with _auth_lock:
        info = _token_store.get(token)
        if info and info['expiresAt'] > time.time():
            user = Account.find_by_id(info['userId'])
            if (user and user['status'] == 'active' and user['role'] in ROLES
                    and roles.role_key(user) == info['role']):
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
    # 浏览器后台发出的 GET 可能省略 Origin。扩展专用请求头不能借用 Web 凭证。
    extension_request = extension_origin or 'X-API-Token' in request.headers
    if not extension_request and path in ('/api/auth/login', '/api/user/info'):
        return None
    if extension_request and (not request.headers.get('X-API-Token', '').strip()
                              or 'Authorization' in request.headers):
        return error_response('请在扩展选项中配对', 403)
    user, scope = _session()
    if not user:
        return error_response('请登录或重新配对扩展', 401)
    if extension_request and scope != 'extension':
        return error_response('请使用扩展配对码', 403)
    g.user, g.scope = user, scope
    g.audit_role, custom = roles.describe_role(user)
    g.permissions = permissions_for(user['role'], demo, custom)
    rule = request.url_rule.rule if request.url_rule else None
    if not allows(g.permissions, scope, request.method, rule):
        if scope == 'extension':
            return error_response('扩展无此权限', 403)
        return error_response('演示模式仅供浏览，不执行此操作' if demo else '当前账号无此权限', 403)
    return enforce_stores(user, rule) if rule else None


@auth_bp.route('/auth/login', methods=['POST'])
@handle_errors
@_auth_write
def login():
    """用户登录（首次登录时用于初始化管理员账户）"""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return error_response('请使用 JSON 提交登录信息', 400)
    if not isinstance(data.get('username'), str) or not isinstance(data.get('password'), str):
        return error_response("请输入账号和密码", 400)
    username = data['username'].strip()
    g.login_name = username
    password = data['password']

    if not username or not password:
        return error_response("用户名和密码不能为空", 400)

    is_bootstrap = Account.count() == 0

    if is_bootstrap:
        # 首次初始化：库中无账户时创建管理员（此后必须用密码登录）
        # 固定用户名 admin：避免任意人用任意用户名抢注管理员
        if username != BOOTSTRAP_USERNAME:
            return error_response(
                f"系统尚未初始化，请使用 {BOOTSTRAP_USERNAME} 账号完成首次设置", 401)
        if not _valid_password(password):
            return error_response("首次设置的管理员密码至少 8 个字符", 400)
        user = Account.create(username, password, nickname=username, role='admin')
        if not user:
            return error_response("初始化管理员账户失败", 500)
        print(f'[安全] 首次初始化管理员账户: {username}')
    else:
        user = Account.verify_password(username, password)
        if not user:
            return error_response("用户名或密码错误", 401)

    if user.get('status') != 'active' or user.get('role') not in ROLES:
        return error_response('账号不可用', 403)
    previous = _token_store.pop(request.cookies.get(_cookie()), None)
    if previous and previous['userId'] != user['id']:
        _revoke(previous['userId'], 'extension')
    demo = current_app.config['DEMO_MODE']
    g.user, g.scope = user, 'web'
    token = _issue_token(user)
    response, code = success_response(data={
        'user': _public_user(user), 'isFirstSetup': is_bootstrap, 'token': token,
        'permissions': _permissions(user, demo), 'demo': demo,
    }, msg='登录成功')
    response.set_cookie(_cookie(), token, httponly=True, samesite='Strict',
                        secure=request.is_secure, path='/')
    return response, code


@auth_bp.get('/user/info')
def get_user_info():
    user, scope = _session()
    demo = current_app.config['DEMO_MODE']
    return success_response(data={
        'user': _public_user(user) if scope == 'web' else None,
        'isLoggedIn': scope == 'web',
        'permissions': _permissions(user, demo) if scope == 'web' else [],
        'needsSetup': not user and Account.count() == 0,
        'demo': demo,
    })


@auth_bp.post('/auth/extension')
@_auth_write
def extension_token():
    _revoke(g.user['id'], 'extension')
    return success_response({'token': _issue_token(g.user, 'extension')})


@auth_bp.delete('/auth/extension')
@_auth_write
def revoke_extension():
    _revoke(g.user['id'], 'extension')
    return success_response(msg='已撤销当前账号的扩展配对码')


def _revoke(user_id, scope=None):
    for key, info in list(_token_store.items()):
        if info['userId'] == user_id and (scope is None or info['scope'] == scope):
            _token_store.pop(key, None)


@auth_bp.post('/auth/logout')
@_auth_write
def logout():
    info = _token_store.pop(_token(), None)
    if info:
        _revoke(info['userId'], 'extension')
    response, code = success_response(msg='已退出登录')
    response.delete_cookie(_cookie(), path='/')
    return response, code


def _valid_password(value):
    return isinstance(value, str) and len(value) >= 8 and bool(value.strip())


@auth_bp.put('/auth/password')
@handle_errors
@_auth_write
def change_password():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not _valid_password(data.get('newPassword')):
        return error_response('新密码至少 8 个字符')
    current = data.get('currentPassword')
    if not isinstance(current, str) or not verify_password(current, g.user['password_hash']):
        return error_response('当前密码不正确')
    if current == data['newPassword']:
        return error_response('新密码不能与当前密码相同')
    Account.update_password(g.user['id'], data['newPassword'])
    _revoke(g.user['id'])
    response, code = success_response(msg='密码已修改，请重新登录')
    response.delete_cookie(_cookie(), path='/')
    return response, code


@auth_bp.get('/accounts')
@handle_errors
def list_accounts():
    return success_response({'list': [_public_user(user) for user in Account.find_all()]})


@auth_bp.post('/accounts')
@handle_errors
@_auth_write
def create_account():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or set(data) - {'username', 'nickname', 'password', 'role', 'storeIds'}:
        return error_response('账号参数无效')
    username = data.get('username')
    nickname = data.get('nickname', '')
    if not isinstance(username, str) or not re.fullmatch(r'[\w.\-]{1,32}', username):
        return error_response('账号限 1 至 32 个字母、汉字、数字、点、下划线或短横线')
    if not isinstance(nickname, str) or len(nickname) > 40:
        return error_response('昵称最多 40 个字符')
    if not _valid_password(data.get('password')):
        return error_response('密码至少 8 个字符')
    access = roles.access_fields(data.get('role'), data.get('storeIds', None if data.get('role') == 'admin' else []))
    try:
        user = Account.create(username, data['password'], nickname.strip(), **access)
    except sqlite3.IntegrityError:
        return error_response('该账号已存在', 409)
    g.audit_target = f"账号 #{user['id']} {username}"
    g.audit_detail = _access_summary(user)
    return success_response(_public_user(user), msg='已创建账号')


def _access_summary(user):
    ids = json.loads(user.get('store_ids') or 'null')
    scope = '全部店铺' if ids is None else '未授权店铺'
    if ids:
        names = {row['id']: row['alias'] for row in query('SELECT id, alias FROM stores')}
        scope = '、'.join(f"{names.get(pk, '已移除店铺')} #{pk}" for pk in ids)
    return ' · '.join((roles.describe_role(user)[0], scope, '正常' if user['status'] == 'active' else '停用'))


@auth_bp.put('/accounts/<int:account_id>')
@handle_errors
@_auth_write
def update_account(account_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data or set(data) - {'nickname', 'role', 'status', 'storeIds'}:
        return error_response('账号参数无效')
    user = Account.find_by_id(account_id)
    if not user:
        return error_response('账号不存在', 404)
    if 'nickname' in data:
        if not isinstance(data['nickname'], str) or len(data['nickname']) > 40:
            return error_response('昵称最多 40 个字符')
        data['nickname'] = data['nickname'].strip() or user['username']
    if data.get('status', user['status']) not in ('active', 'disabled'):
        return error_response('角色或状态无效')
    if 'role' in data or 'storeIds' in data:
        key = data.pop('role', roles.role_key(user))
        previous = json.loads(user.get('store_ids') or 'null')
        if key == 'admin':
            previous = None
        elif user['role'] == 'admin':
            previous = []
        data.update(roles.access_fields(key, data.pop('storeIds', previous)))
    changed = any(key in data and data[key] != user[key] for key in ('role', 'custom_role_id', 'store_ids', 'status'))
    if changed and account_id == g.user['id']:
        return error_response('不能停用自己或修改自己的角色', 403)
    updated = Account.update(account_id, **data)
    g.audit_target = f"账号 #{account_id} {user['username']}"
    g.audit_detail = f'{_access_summary(user)} → {_access_summary(updated)}' if changed else '更新昵称'
    if changed:
        _revoke(account_id)
    return success_response(_public_user(updated), msg='已更新账号')


@auth_bp.put('/accounts/<int:account_id>/password')
@handle_errors
@_auth_write
def reset_password(account_id):
    if account_id == g.user['id']:
        return error_response('请从账号菜单修改自己的密码', 403)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not _valid_password(data.get('newPassword')):
        return error_response('新密码至少 8 个字符')
    account = Account.find_by_id(account_id)
    if not account:
        return error_response('账号不存在', 404)
    g.audit_target = f"账号 #{account_id} {account['username']}"
    Account.update_password(account_id, data['newPassword'])
    _revoke(account_id)
    return success_response(msg='密码已重置，原会话和配对码已失效')


@auth_bp.get('/roles')
@handle_errors
def list_roles():
    return success_response({'list': roles.list_roles(), 'permissions': CATALOG, 'requires': REQUIRES})


@auth_bp.post('/roles')
@auth_bp.put('/roles/<int:role_id>')
@handle_errors
@_auth_write
def save_role(role_id=None):
    previous = None
    if role_id is not None:
        previous = next((role for role in roles.list_roles() if role['id'] == role_id), None)
        if not previous:
            return error_response('角色不存在', 404)
    try:
        role = roles.save_role(request.get_json(silent=True), role_id)
    except sqlite3.IntegrityError:
        return error_response('角色名称已存在', 409)
    if previous:
        for member in query('SELECT id FROM accounts WHERE custom_role_id=?', (role_id,)):
            _revoke(member['id'])
    g.audit_target = f"角色 #{role['id']} {role['name']}"
    before = set(previous['permissions']) if previous else set()
    after = set(role['permissions'])
    g.audit_detail = '、'.join(('新增' if k in after else '移除') + CATALOG[k] for k in sorted(before ^ after))
    if previous and previous['name'] != role['name']:
        g.audit_detail = f"原名称 {previous['name']} " + g.audit_detail
    return success_response(role, msg='角色已保存')


@auth_bp.delete('/roles/<int:role_id>')
@handle_errors
@_auth_write
def delete_role(role_id):
    row = query('SELECT name FROM custom_roles WHERE id=?', (role_id,), one=True)
    if not row:
        return error_response('角色不存在', 404)
    try:
        execute('DELETE FROM custom_roles WHERE id=?', (role_id,))
    except sqlite3.IntegrityError:
        return error_response('该角色仍有关联账号，请先调整账号角色', 409)
    g.audit_target = f"角色 #{role_id} {row['name']}"
    return success_response(msg='角色已删除')
