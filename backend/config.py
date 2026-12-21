# Modified by Yun-ERP maintainers for the local, authenticated community edition.
"""
Yun-ERP - 应用配置模块
管理环境变量、路径配置、应用常量
"""
import os

# 基础路径
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEMO = os.environ.get('YUN_ERP_DEMO') == '1'
# Use the same layout under a persistent Windows or container data directory.
DATA_ROOT = os.path.abspath(os.environ.get('YUN_ERP_DATA_DIR') or os.path.join(BASE_DIR, 'data'))
DATA_DIR = os.path.join(DATA_ROOT, 'demo') if DEMO else DATA_ROOT

# 确保 data 目录存在
os.makedirs(DATA_DIR, exist_ok=True)

# 加载 .env 文件（如果存在）
_env_file = os.path.join(BASE_DIR, '.env')
if not DEMO and os.path.exists(_env_file):
    with open(_env_file, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            if '=' in line:
                key, val = line.split('=', 1)
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = val

# Flask 配置
class Config:
    """开发环境配置"""
    # DEBUG 默认关闭，通过环境变量 FLASK_DEBUG=1 显式开启
    DEMO_MODE = DEMO
    DEBUG = not DEMO and os.environ.get('FLASK_DEBUG', '0') == '1'

    # SECRET_KEY：优先读环境变量；未配置时生成随机值并持久化到 data/.secret_key
    # （必须持久化：店铺 api_key / 会话 Cookie / AI Key 的加密密钥由它派生，
    #   每次启动随机生成会导致旧密文永久无法解密）
    SECRET_KEY = os.environ.get('SECRET_KEY', '')
    if not SECRET_KEY:
        import secrets as _secrets
        _key_file = os.path.join(DATA_DIR, '.secret_key')
        _existing = ''
        try:
            if os.path.isfile(_key_file):
                with open(_key_file, 'r', encoding='utf-8') as _fp:
                    _existing = _fp.read().strip()
        except OSError:
            _existing = ''
        if _existing:
            SECRET_KEY = _existing
        else:
            SECRET_KEY = _secrets.token_hex(32)
            try:
                os.makedirs(DATA_DIR, exist_ok=True)
                with open(_key_file, 'w', encoding='utf-8') as _fp:
                    _fp.write(SECRET_KEY)
                try:
                    os.chmod(_key_file, 0o600)
                except OSError:
                    pass
                print('[安全提示] 已在当前数据目录生成 .secret_key。请妥善备份。')
            except OSError as _exc:
                print(f'[安全警告] SECRET_KEY 无法持久化（{_exc}），重启后旧密文将无法解密。')
        if not os.environ.get('SECRET_KEY'):
            print('[安全提示] 建议在 .env 中设置固定的 SECRET_KEY，并将该文件移出版本库。')

    # 只有管理端和浏览器扩展后台能访问本机 API。
    _DEFAULT_CORS_ORIGINS = ','.join([
        r'^http://localhost(:\d+)?$',
        r'^http://127\.0\.0\.1(:\d+)?$',
        r'^http://\[::1\](:\d+)?$',
        r'^chrome-extension://[a-p]{32}$',
    ])
    CORS_ALLOWED_ORIGINS = [
        o.strip() for o in os.environ.get(
            'CORS_ALLOWED_ORIGINS', _DEFAULT_CORS_ORIGINS
        ).split(',') if o.strip()
    ] or [r'^http://localhost(:\d+)?$']

    # 本地单机版只允许回环地址。
    HOST = '127.0.0.1' if DEMO else os.environ.get('HOST', '127.0.0.1')
    PORT = 5001 if DEMO else int(os.environ.get('PORT', '5000') or 5000)

    # 旧 JSON 数据路径（仅供历史版本兼容；迁移后业务读写使用 SQLite）
    PRODUCTS_FILE = os.path.join(DATA_DIR, 'products.json')
    NOTICES_FILE = os.path.join(DATA_DIR, 'notices.json')
    USERS_FILE = os.path.join(DATA_DIR, 'users.json')
    PUBLISH_TASKS_FILE = os.path.join(DATA_DIR, 'publish_tasks.json')
    PUBLISH_RECORDS_FILE = os.path.join(DATA_DIR, 'publish_records.json')

    # 数据库配置
    DB_PATH = os.path.join(DATA_DIR, 'yunerp.db')

    # 分页默认值
    DEFAULT_PAGE = 1
    DEFAULT_PAGE_SIZE = 10
    MAX_PAGE_SIZE = 100

    # Token 有效期（小时）
    TOKEN_EXPIRE_HOURS = 24

    # ===== AI 类目匹配配置 =====
    # 支持的提供商: deepseek / qwen
    AI_PROVIDER = os.environ.get('AI_PROVIDER', 'deepseek')

    # DeepSeek 配置 (https://platform.deepseek.com)
    DEEPSEEK_API_KEY = os.environ.get('DEEPSEEK_API_KEY', '')
    DEEPSEEK_BASE_URL = 'https://api.deepseek.com/v1'
    DEEPSEEK_MODEL = 'deepseek-chat'

    # 通义千问配置 (https://dashscope.console.aliyun.com)
    QWEN_API_KEY = os.environ.get('QWEN_API_KEY', '')
    QWEN_BASE_URL = 'https://dashscope.aliyuncs.com/compatible-mode/v1'
    QWEN_MODEL = 'qwen-plus'

    # AI 匹配缓存文件（已弃用：AI 匹配结果现统一存入 SQLite category_mappings 表）
    AI_CATEGORY_CACHE_FILE = os.path.join(DATA_DIR, 'ai_category_cache.json')

    # ===== 图片托管配置 =====
    # 图片上传目录
    UPLOAD_DIR = os.path.join(DATA_DIR, 'uploads')
    # 图片发布使用独立对象存储，管理端口仅用于本机预览。
    IMAGE_BASE_URL = os.environ.get('IMAGE_BASE_URL', '')
    # 单张图片大小限制（字节），默认 10MB
    MAX_IMAGE_SIZE = 10 * 1024 * 1024

    # ===== 对象存储配置（可选，生产环境推荐）=====
    # 存储类型: local（默认本地存储）/ qiniu（七牛云 Kodo）/ tencent（腾讯云 COS、轻量对象存储）
    # 配置为 qiniu / tencent 后，图片转存时自动上传到对象存储，返回永久公网 URL
    # 七牛云注册: https://portal.qiniu.com （有免费 10GB 额度）
    # 腾讯云控制台: https://console.cloud.tencent.com/cos
    OBJECT_STORAGE_TYPE = os.environ.get('OBJECT_STORAGE_TYPE', 'local')
    # 七牛云凭证
    QINIU_ACCESS_KEY = os.environ.get('QINIU_ACCESS_KEY', '')
    QINIU_SECRET_KEY = os.environ.get('QINIU_SECRET_KEY', '')
    QINIU_BUCKET = os.environ.get('QINIU_BUCKET', '')
    # 七牛云绑定域名（CDN 加速域名），如 https://cdn.example.com
    QINIU_DOMAIN = os.environ.get('QINIU_DOMAIN', '')

    # ===== 腾讯云对象存储（COS / 轻量对象存储）=====
    # 访问密钥：腾讯云控制台 → 访问管理 → API 密钥管理
    TENCENT_SECRET_ID = os.environ.get('TENCENT_SECRET_ID', '')
    TENCENT_SECRET_KEY = os.environ.get('TENCENT_SECRET_KEY', '')
    # 存储桶名称，COS 为「名字-appid」，如 yunerp-1250000000
    TENCENT_BUCKET = os.environ.get('TENCENT_BUCKET', '')
    # 地域，如 ap-guangzhou（留空时必须填 TENCENT_ENDPOINT）
    TENCENT_REGION = os.environ.get('TENCENT_REGION', '')
    # 上传域名 / Endpoint（可选，轻量对象存储填控制台给的访问域名；
    # 留空则按 <bucket>.cos.<region>.myqcloud.com 自动拼）
    TENCENT_ENDPOINT = os.environ.get('TENCENT_ENDPOINT', '')
    # 公网访问域名（可选，绑定了 CDN / 自定义域名时填；留空则用上传域名）
    TENCENT_DOMAIN = os.environ.get('TENCENT_DOMAIN', '')

    # ===== 价格换算配置 =====
    # 采集 1688 商品时，货源价为人民币(CNY)
    # 根据店铺合同币种自动选择汇率：
    #   - CNY 店铺：汇率=1（无需换算，仅加利润率）
    #   - RUB 店铺：汇率≈12~13（CNY→RUB，按实际配置）
    # 汇率和利润率均可在 .env 中配置，或通过 /api/config/pricing 接口动态调整
    EXCHANGE_RATE_CNY_TO_RUB = float(os.environ.get('EXCHANGE_RATE_CNY_TO_RUB', '12.5'))
    # 接口盒子：默认使用示例公共凭证，可替换为个人凭证以独享调用频次。
    # 自动查询的开关与计划由定时任务页面管理，首次安装默认关闭。
    EXCHANGE_RATE_API_ID = os.environ.get('EXCHANGE_RATE_API_ID', '')
    EXCHANGE_RATE_API_KEY = os.environ.get('EXCHANGE_RATE_API_KEY', '')
    PROFIT_MARGIN = float(os.environ.get('PROFIT_MARGIN', '1.3'))
    # 划线价系数（建议售价 × 此系数 = 划线价）
    OLD_PRICE_RATIO = float(os.environ.get('OLD_PRICE_RATIO', '1.2'))


class ProductionConfig(Config):
    """生产环境配置"""
    DEBUG = False
    # 生产环境 SECRET_KEY 必须显式配置，否则启动时已生成随机值并告警
    SECRET_KEY = os.environ.get('SECRET_KEY', Config.SECRET_KEY)
