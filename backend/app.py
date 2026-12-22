# Modified by Yun-ERP maintainers for the local, authenticated community edition.
"""
Flask 应用主入口
Yun-ERP 后端服务的启动文件
同时提供前端静态文件服务，实现前后端一体化部署
"""
import os
import sys
import re
import json
import threading
import time
import urllib.request
import urllib.error
import urllib.parse
from pathlib import Path
from flask import Flask, redirect, send_from_directory, send_file, Response, request as flask_request_obj
from flask_cors import CORS
from config import Config
from db import init_db
from routes import register_blueprints
from utils.response import error_response
from utils import net_guard
from utils.http_compression import register_gzip_compression
from utils.http_logging import configure_http_logging

# Windows 发行包内的页面位于 _internal，独立扩展目录与程序同级。
APP_VERSION = Path(__file__).with_name('VERSION').read_text(encoding='ascii').strip()
_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND_DIR = os.path.join(getattr(sys, '_MEIPASS', _root), 'frontend-next', 'dist')
EXTENSION_DIR = os.path.join(os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else _root, 'extension')


def _resolve_inside(base_dir, filename):
    """把用户提供的相对路径限制在 base_dir 内部，防目录穿越

    Returns:
        str | None: 安全的绝对路径；越界时返回 None
    """
    if not filename:
        return None
    base = os.path.realpath(base_dir)
    target = os.path.realpath(os.path.join(base, filename))
    if target == base:
        return None
    if not target.startswith(base + os.sep):
        return None
    return target


def create_app(config_class=Config):
    """应用工厂函数"""

    if '*' in config_class.CORS_ALLOWED_ORIGINS:
        raise ValueError('CORS_ALLOWED_ORIGINS 必须指定具体来源，请移除通配符 *')
    if config_class.HOST not in ('localhost', '127.0.0.1', '::1'):
        raise ValueError('本地版仅允许监听 localhost、127.0.0.1 或 ::1')
    configure_http_logging()
    app = Flask(
        __name__,
        static_folder=None,  # 禁用默认静态文件路由，手动控制
    )
    app.config.from_object(config_class)

    # 限制单个请求体大小，避免超大上传占满内存/磁盘（图片接口另有 10MB 逐张校验）
    app.config['MAX_CONTENT_LENGTH'] = app.config.get('MAX_CONTENT_LENGTH') or 64 * 1024 * 1024

    # 初始化数据库
    init_db()
    if config_class.DEMO_MODE:
        from demo import seed_demo
        seed_demo()
    else:
        from services.online_product_sync_service import recover_interrupted_runs
        recover_interrupted_runs()
        from services.work_queue import recover
        recover()

    # 启用跨域支持（来源通过 CORS_ALLOWED_ORIGINS 收敛，默认仅允许本地与扩展）
    _cors_origins = config_class.CORS_ALLOWED_ORIGINS
    CORS(app, resources={
        r"/api/*": {
            "origins": _cors_origins,
            "methods": ["GET", "POST", "PUT", "DELETE", "OPTIONS"],
            "allow_headers": ["Content-Type", "Authorization", "X-API-Token"],
        },
        r"/frontend/*": {
            "origins": _cors_origins,
        },
    })

    # ===== 安全响应头 + Origin 服务端校验 =====
    # CORS 只约束浏览器「能否读取响应」，不阻止请求真正执行；
    # 因此这里在服务端再拦一层：携带 Origin 且不在白名单内的请求直接 403。
    def _compile_origin(pattern):
        """把配置里的来源写成正则；纯字符串自动转为整串匹配，避免前缀绕过"""
        if any(ch in pattern for ch in '*?[]()^$\\|+'):
            return re.compile(pattern)
        return re.compile('^' + re.escape(pattern) + '$')

    _origin_patterns = [_compile_origin(p) for p in _cors_origins]

    from routes.auth_routes import guard_request

    @app.before_request
    def _guard_origin():
        return guard_request(_origin_patterns, config_class.DEMO_MODE)

    @app.after_request
    def _security_headers(response):
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        # 富内容编辑器需要一个同源 iframe，因此用 SAMEORIGIN 而非 DENY
        response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
        response.headers.setdefault('Referrer-Policy', 'no-referrer')
        if flask_request_obj.path.startswith(('/api/', '/uploads/')):
            response.headers['Cache-Control'] = 'private, no-store'
        return response

    # 为静态 JS/CSS/HTML 与 JSON API 响应启用按需 gzip 压缩（静态资源按 ETag 缓存压缩结果）
    register_gzip_compression(app)

    # 注册蓝图路由
    register_blueprints(app)

    if not config_class.DEMO_MODE:
        from routes.audit_routes import audit_bp, log_operation
        app.register_blueprint(audit_bp, url_prefix='/api')
        app.after_request(log_operation)

        # 启动定时任务调度器（debug reloader 父进程不启动，避免重复调度）
        if os.environ.get('WERKZEUG_RUN_MAIN') == 'true' or os.environ.get('FLASK_DEBUG') != '1':
            try:
                from services.scheduler_service import init_scheduler
                with app.app_context():
                    init_scheduler()
            except Exception as e:
                print(f'[启动] 定时任务调度器初始化异常: {e}')

        # 启动时检查并触发 Ozon 类目映射库后台同步（30 天 TTL，超时自动同步）
        try:
            from services.category_sync_service import init_sync_on_startup
            init_sync_on_startup()
        except Exception as e:
            print(f'[启动] 类目映射库同步初始化异常: {e}')

        # 启动后台发布状态轮询线程（每 60 秒刷新一次 processing 状态的发布任务）
        _start_publish_status_poller()

        # 恢复服务重启前卡住的 pending 发布任务（线程池丢失的任务重新入队）
        try:
            from services.publish_service import PublishService
            PublishService.recover_stuck_tasks()
        except Exception as e:
            print(f'[启动] 恢复卡住任务异常: {e}')

    # ===== 前端静态文件服务 =====

    # MIME 类型映射表
    _MIME_MAP = {
        '.html': 'text/html',
        '.css': 'text/css',
        '.js': 'application/javascript',
        '.json': 'application/json',
        '.png': 'image/png',
        '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
        '.svg': 'image/svg+xml',
        '.ico': 'image/x-icon',
        '.woff': 'font/woff', '.woff2': 'font/woff2',
        '.webp': 'image/webp',
    }

    def _serve_static_file(base_dir, filename):
        """统一的静态文件服务函数（路径严格限制在 base_dir 内）"""
        file_path = _resolve_inside(base_dir, filename)
        if not file_path or not os.path.isfile(file_path):
            return error_response(f"文件不存在: {filename}", 404)
        ext = os.path.splitext(file_path)[1].lower()
        mimetype = _MIME_MAP.get(ext)
        response = send_file(file_path, mimetype=mimetype)
        # Revalidate assets with ETag/Last-Modified instead of downloading unchanged
        # scripts and styles again. HTML and configuration responses remain no-store.
        cacheable = ext in ('.js', '.css', '.png', '.jpg', '.jpeg', '.svg', '.ico', '.woff', '.woff2', '.webp')
        response.headers['Cache-Control'] = 'no-cache, must-revalidate' if cacheable else 'no-cache, no-store, must-revalidate'
        return response

    @app.route('/frontend/<path:filename>')
    def serve_frontend(filename):
        """提供前端文件服务（HTML/CSS/JS/图片等）"""
        return _serve_static_file(FRONTEND_DIR, filename)

    # 前端子目录的相对路径映射（匹配 HTML 中的 css/ js/ assets/ 引用）
    @app.route('/css/<path:filename>')
    def serve_css(filename):
        return _serve_static_file(os.path.join(FRONTEND_DIR, 'css'), filename)

    @app.route('/js/<path:filename>')
    def serve_js(filename):
        return _serve_static_file(os.path.join(FRONTEND_DIR, 'js'), filename)

    @app.route('/assets/<path:filename>')
    def serve_assets(filename):
        return _serve_static_file(os.path.join(FRONTEND_DIR, 'assets'), filename)

    @app.route('/vendor/<path:filename>')
    def serve_vendor(filename):
        """提供前端自托管的第三方库（tailwind/lucide/字体）

        index.html 以相对路径 vendor/... 引用，在根路径 / 访问时会解析成
        /vendor/...，必须显式映射；否则会落到首页兜底路由返回 HTML，
        导致脚本以 text/html 类型加载而全部失效（页面样式/图标全丢）。
        """
        return _serve_static_file(os.path.join(FRONTEND_DIR, 'vendor'), filename)

    @app.route('/extension/<path:filename>')
    def serve_extension(filename):
        """提供浏览器扩展文件服务"""
        return _serve_static_file(EXTENSION_DIR, filename)

    @app.route('/favicon.svg')
    def serve_favicon_svg():
        return _serve_static_file(FRONTEND_DIR, 'favicon.svg')

    @app.route('/next')
    @app.route('/next/')
    @app.route('/next/<path:_sub>')
    def redirect_legacy_next(_sub=''):
        """兼容过渡期 /next 入口，直接重定向至根路径 /"""
        return redirect('/', code=302)

    # ===== 首页路由：重定向到前端页面 =====

    @app.route('/')
    def index():
        """根路径直接返回前端首页"""
        index_path = os.path.join(FRONTEND_DIR, 'index.html')
        if os.path.isfile(index_path):
            return send_file(index_path, mimetype='text/html')
        # 前端不存在时显示 API 文档
        return _api_docs_page()

    @app.route('/favicon.ico')
    def favicon():
        """网站图标"""
        icon_path = os.path.join(FRONTEND_DIR, 'assets', 'icons', 'favicon.ico')
        if os.path.isfile(icon_path):
            return send_file(icon_path, mimetype='image/x-icon')
        return '', 204

    # ===== 错误处理 =====

    @app.errorhandler(404)
    def not_found(e):
        # 对于非 /api/ 开头的请求，回退到前端 index.html（SPA 兼容）
        # 但带扩展名的资源请求必须返回 404：否则资源路径写错时会拿到一份 HTML 200，
        # 浏览器按 MIME 拒绝执行，表现为“样式/图标全部消失”且难以定位。
        from flask import request as flask_request
        path = flask_request.path
        looks_like_asset = bool(os.path.splitext(path)[1])
        if (not path.startswith('/api/') and not path.startswith('/extension/')
                and not looks_like_asset):
            index_path = os.path.join(FRONTEND_DIR, 'index.html')
            if os.path.isfile(index_path):
                return send_file(index_path, mimetype='text/html')
        return error_response(f"资源不存在: {path}", 404)

    @app.errorhandler(405)
    def method_not_allowed(e):
        return error_response("请求方法不允许", 405)

    @app.errorhandler(500)
    def server_error(e):
        if app.config.get('DEBUG'):
            raise e
        return error_response("服务器内部错误", 500)

    @app.errorhandler(400)
    def bad_request(e):
        return error_response("请求参数错误", 400)

    @app.errorhandler(413)
    def payload_too_large(e):
        limit_mb = (app.config.get('MAX_CONTENT_LENGTH') or 0) // 1024 // 1024
        return error_response(f"上传内容过大（单次请求上限 {limit_mb}MB）", 413)

    # ===== 健康检查接口 =====

    @app.route('/api/health', methods=['GET'])
    def health_check():
        from flask import jsonify
        return jsonify({
            "code": 200,
            "msg": "Yun-ERP 运行正常",
            "data": {"service": "yun-erp-api", "version": APP_VERSION}
        })

    # ===== 图片代理接口（解决1688/淘宝等防盗链问题） =====

    @app.route('/api/image_proxy', methods=['GET'])
    def image_proxy():
        """图片代理：通过后端转发请求，绕过浏览器Referer限制"""
        target_url = flask_request_obj.args.get('url', '')
        if not target_url:
            return error_response("缺少 url 参数", 400)

        try:
            # net_guard 负责：协议白名单、内网/保留地址拦截、重定向逐跳校验、响应体上限
            data, content_type = net_guard.open_url(
                target_url,
                timeout=10,
                max_bytes=Config.MAX_IMAGE_SIZE,
                headers={
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                    'Referer': 'https://detail.1688.com/',
                    'Accept': 'image/webp,image/apng,image/*,*/*;q=0.8',
                },
            )
        except net_guard.BlockedURLError as e:
            return error_response(f"图片地址被拒绝: {e}", 400)
        except urllib.error.HTTPError as e:
            return error_response(f"图片请求失败: HTTP {e.code}", 502)
        except Exception as e:
            return error_response(f"图片代理失败: {str(e)}", 502)

        response = Response(data, content_type=content_type or 'image/jpeg')
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    # ===== 图片上传/托管接口（发布到 Ozon 必需） =====
    # Ozon API 只接受公网可访问的图片 URL，不接受 base64 或本地文件。
    # 编辑接口只保存到本地 data/uploads/；发布服务负责上传 OSS 或生成公网地址。

    import uuid as _uuid
    import base64 as _base64
    UPLOAD_DIR = Config.UPLOAD_DIR
    os.makedirs(UPLOAD_DIR, exist_ok=True)

    def _save_image_data(image_data, ext='jpg'):
        """编辑阶段只存本地草稿，返回可预览地址；发布时再上传 OSS。"""
        from services.storage_service import save_draft_image
        return save_draft_image(image_data, ext)

    @app.route('/api/images/upload', methods=['POST'])
    def upload_image():
        """上传图片到本地草稿（不上传七牛云或腾讯云）

        支持两种方式：
        1. multipart/form-data 上传文件（field name: file）
        2. JSON body 传 base64（{image: "data:image/jpeg;base64,..."}）

        返回：{code: 200, data: {url: "/uploads/draft-<hash>.jpg", draft: true, storage: "local"}}
        """
        from flask import jsonify

        try:
            # 方式1：multipart 文件上传
            if 'file' in flask_request_obj.files:
                file = flask_request_obj.files['file']
                if not file or not file.filename:
                    return error_response("未选择文件", 400)

                # 检查文件大小
                file.seek(0, 2)
                size = file.tell()
                file.seek(0)
                if size > Config.MAX_IMAGE_SIZE:
                    return error_response(f"图片大小超过限制（{Config.MAX_IMAGE_SIZE // 1024 // 1024}MB）", 400)

                # 获取扩展名
                ext = os.path.splitext(file.filename)[1].lower().lstrip('.')
                if ext not in ('jpg', 'jpeg', 'png', 'webp', 'gif'):
                    ext = 'jpg'

                image_data = file.read()
                image_url = _save_image_data(image_data, ext)

            # 方式2：base64 JSON 上传
            else:
                data = flask_request_obj.get_json()
                if not data or 'image' not in data:
                    return error_response("缺少 file 或 image 参数", 400)

                base64_str = data['image']
                # 解析 data URI 格式：data:image/jpeg;base64,/9j/4AAQ...
                if base64_str.startswith('data:'):
                    # 提取 MIME 类型和 base64 数据
                    header, _, base64_data = base64_str.partition(',')
                    ext = 'jpg'
                    if 'image/png' in header:
                        ext = 'png'
                    elif 'image/webp' in header:
                        ext = 'webp'
                    elif 'image/gif' in header:
                        ext = 'gif'
                    base64_str = base64_data
                else:
                    ext = 'jpg'

                try:
                    image_data = _base64.b64decode(base64_str)
                except Exception:
                    return error_response("base64 解码失败", 400)

                if len(image_data) > Config.MAX_IMAGE_SIZE:
                    return error_response(f"图片大小超过限制（{Config.MAX_IMAGE_SIZE // 1024 // 1024}MB）", 400)

                image_url = _save_image_data(image_data, ext)

            # 从 URL 中提取文件名用于响应
            filename = image_url.rsplit('/', 1)[-1] if '/' in image_url else ''

            return jsonify({
                "code": 200,
                "msg": "图片已保存到本地草稿，发布时上传云端",
                "data": {"url": image_url, "filename": filename, "storage": "local", "draft": True}
            })

        except Exception as e:
            return error_response(f"图片上传失败: {str(e)}", 500)

    @app.route('/api/images/transfer', methods=['POST'])
    def transfer_images():
        """Stage external images locally. Cloud promotion belongs to publication only."""
        from flask import jsonify
        from services.image_transfer_service import prepare_image_url
        from services.storage_service import _get_storage_config

        data = flask_request_obj.get_json()
        if not isinstance(data, dict) or not isinstance(data.get('images'), list) or not data['images']:
            return error_response("images 必须是非空数组", 400)
        cfg = _get_storage_config()
        results = []
        for original in data['images']:
            result = {'original': original, 'url': '', 'success': False}
            try:
                result['url'] = prepare_image_url(original, cfg=cfg)
                result['success'] = True
            except Exception as exc:
                result['error'] = str(exc)
            results.append(result)
        count = sum(1 for result in results if result['success'])
        return jsonify({'code': 200, 'msg': f'草稿图片已保存（成功 {count}/{len(results)}），发布时上传云端',
                        'data': {'results': results}})

    @app.route('/uploads/<path:filename>')
    def serve_uploaded_image(filename):
        """仅允许登录用户预览本地图片"""
        # 防止目录遍历攻击
        safe_name = os.path.basename(filename)
        filepath = os.path.join(UPLOAD_DIR, safe_name)
        if not os.path.isfile(filepath):
            return error_response("图片不存在", 404)

        ext = os.path.splitext(safe_name)[1].lower()
        mime_map = {
            '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
            '.png': 'image/png', '.webp': 'image/webp',
            '.gif': 'image/gif',
        }
        mimetype = mime_map.get(ext, 'image/jpeg')
        response = send_file(filepath, mimetype=mimetype)
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    # 提供独立实现的最小模板及结构校验，避免分发第三方编辑器。
    @app.route('/api/rich_content/template/<template_type>')
    def rich_template(template_type):
        from utils.response import success_response
        if template_type == 'desktop':
            return success_response({'version': 0.3, 'content': []})
        if template_type == 'schema':
            return success_response({
                'type': 'object', 'required': ['content', 'version'],
                'properties': {'version': {'type': 'number'}, 'content': {
                    'type': 'array', 'items': {'type': 'object', 'required': ['widgetName']}}},
            })
        return error_response('未知的模板类型', 404)

    @app.route('/api/rich_content/editor', methods=['GET'])
    def get_rich_content_editor():
        from flask import render_template
        return render_template('rich_editor.html')

    return app


def _api_docs_page():
    """API 文档页面（仅在前端不可用时展示）"""
    return '''
<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <title>Yun-ERP</title>
  <style>
    body { font-family: -apple-system, sans-serif; max-width: 680px; margin: 60px auto; padding: 20px; color: #333; }
    h1 { color: #FF6B35; }
    .card { background:#f8f9fa; border-radius:12px; padding:20px; margin:16px 0; border:1px solid #e5e7eb; }
    .endpoint { background: #fff; padding:10px 14px; border-radius:8px; margin:6px 0; font-family:monospace; font-size:13px; border:1px solid #eee; display:flex;align-items:center;gap:10px;}
    .method { display:inline-block; padding:3px 10px; border-radius:6px; font-size:11px; font-weight:bold; min-width:48px;text-align:center;}
    .get { background:#dbeafe;color:#1d4ed8; } .post { background:#dcfce7;color:#16a34a; }
    .put { background:#fef3c7;color:#d97706; } .delete { background:#fee2e2;color:#dc2626; }
    a.btn { display:inline-block; padding:10px 24px; background:#FF6B35;color:white;border-radius:20px;font-weight:600;text-decoration:none;margin-top:8px; }
    a.btn:hover { opacity:.9; }
  </style>
</head>
<body>
  <h1>Yun-ERP</h1>
  <div class="card">
    <p style="font-size:15px;color:#555;">后端服务运行正常。点击下方按钮打开前端管理面板：</p>
    <a class="btn" href="/frontend/index.html">打开 ERP 管理面板 →</a>
  </div>
  <h3>API 接口列表</h3>
  <div class="endpoint"><span class="method get">GET</span> /api/health &nbsp; 健康检查</div>
  <div class="endpoint"><span class="method get">GET</span> /api/products &nbsp; 商品列表</div>
  <div class="endpoint"><span class="method post">POST</span> /api/products/collect &nbsp; 商品采集</div>
  <div class="endpoint"><span class="method put">PUT</span> /api/products/&lt;id&gt; &nbsp; 更新商品</div>
  <div class="endpoint"><span class="method delete">DELETE</span> /api/products/&lt;id&gt; &nbsp; 删除商品</div>
  <div class="endpoint"><span class="method post">POST</span> /api/publish &nbsp; 提交发布任务</div>
  <div class="endpoint"><span class="method get">GET</span> /api/publish/&lt;task_id&gt;/status &nbsp; 发布状态</div>
  <div class="endpoint"><span class="method post">POST</span> /api/ai/generate &nbsp; AI 内容生成</div>
  <div class="endpoint"><span class="method get">GET</span> /api/notices &nbsp; 公告列表</div>
  <div class="endpoint"><span class="method post">POST</span> /api/auth/login &nbsp; 用户登录</div>
  <div class="endpoint"><span class="method get">GET</span> /api/user/info &nbsp; 用户信息</div>
</body>
</html>
'''


def _start_publish_status_poller():
    """启动后台线程，定时轮询 processing 状态的发布任务

    每 60 秒执行一次：
    - `refresh_all_processing()`：刷新处理中的任务状态
    - `refresh_recent_published()`：按 10/30/60 分钟间隔分批复核近期发布任务，抓 Ozon 审核错误
    线程设为 daemon，随主进程退出自动终止。
    在 Flask debug 模式下，reloader 会启动两个进程，仅在子进程（WERKZEUG_RUN_MAIN=true）中启动轮询。
    """
    # debug 模式下 reloader 父进程不启动（避免重复轮询）
    if os.environ.get('WERKZEUG_RUN_MAIN') != 'true' and os.environ.get('FLASK_DEBUG') == '1':
        return

    def _poll_loop():
        while True:
            try:
                time.sleep(60)
                from services.publish_service import PublishService
                # Recover local queue work before spending time querying Ozon.
                PublishService.recover_stale_tasks()
                PublishService.refresh_all_processing()
                # Ozon 审核结论比 imported 晚很多，需复核近期已发布的商品，
                # 否则 ERP 一直显示“已发布”而 Ozon 后台是“商品中的错误”。
                PublishService.refresh_recent_published()
            except Exception as e:
                print(f'[后台轮询] 异常: {e}')

    thread = threading.Thread(target=_poll_loop, daemon=True, name='publish-poller')
    thread.start()
    print('[启动] 发布状态后台轮询线程已启动（每 60 秒刷新一次）')


if __name__ == '__main__':
    app = create_app()
    host = Config.HOST.strip() or '127.0.0.1'
    port = Config.PORT
    debug = Config.DEBUG
    app.run(host=host, port=port, debug=debug, threaded=True)
