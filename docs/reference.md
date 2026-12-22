<!-- Modified by Yun-ERP maintainers. Reference material moved from README.md. -->
# Yun-ERP 使用与开发参考

[返回首页](../README.md) · [English guide](../README.en.md) · [升级与回退](upgrade.md)

以下命令均从源码仓库根目录运行。使用 Windows 便携包时，可在 [GitHub 上阅读本文](https://github.com/Jason-24/yun-erp-community/blob/main/docs/reference.md)以访问源码和专题文档。

| 想了解什么 | 从这里开始 |
| --- | --- |
| 页面和账号 | [页面导航](#页面导航) · [角色与店铺范围](#账号与权限) |
| 运行配置 | [环境变量](#配置) · [数据与备份](#数据与备份) |
| 日常操作 | [业务说明](#业务说明) · [常见问题](#常见问题) · [专题文档](#专题文档) |
| 参与开发 | [目录结构](#目录结构) · [前端热更新](#前端热更新) · [验证命令](#验证命令) · [常用接口](#常用接口) |
| Windows 构建 | [从 Actions 下载开发构建](#从-actions-下载开发构建) · [本地打包](#构建-windows-便携包) |

## 页面导航

[Vue Router](../frontend-next/src/router/index.ts) 使用 Hash 路由，根路径默认跳转到 `#/home`。例如，访问 `http://127.0.0.1:5000/#/collect` 可直接打开采集箱。

| 导航分组 | 页面与路径 |
| --- | --- |
| 核心运营 | 工作台 `#/home`、采集箱 `#/collect`、编辑商品 `#/collect/edit/:id`、上架记录 `#/publish`、在线商品 `#/online-products`、任务中心 `#/tasks` |
| 店铺与数据 | 店铺管理 `#/store-manage`、仓库管理 `#/warehouses`、销售统计 `#/sales`、订单管理 `#/orders`、结算与利润 `#/finance` |
| 定价与资料 | 定价计算器 `#/calculator`、类目佣金 `#/commissions`、汇率设置 `#/exchange-rate`、类目资料 `#/ozon-data` |
| AI 与素材 | AI 文案 `#/ai-write`、AI 图片 `#/ai-image`、图片库 `#/gallery` |
| 系统设置 | 账号与权限 `#/accounts`、角色管理 `#/roles`、操作日志 `#/operation-logs`、定时任务 `#/jobs`、AI 模型配置 `#/model-manage`、图片存储 `#/settings`、数据库设置 `#/database-settings`、备份与恢复 `#/backups` |

编辑页的 `:id` 使用 ERP 商品 ID，即采集接口返回的 `data.id`。同一商品的货源平台编号保存在 `productId`。顶部页签上的圆点表示有未保存的更改。

## 账号与权限

管理员在正式工作台的「系统设置 → [账号与权限](http://127.0.0.1:5000/#/accounts)」新增账号、调整角色、停用或启用账号、重置他人密码。所有账号都在本机使用。角色决定可用的功能，店铺范围决定可访问的业务数据。新建账号默认只读，未选店铺时无法访问店铺业务数据。

| 角色 | 可以使用的功能 |
| --- | --- |
| 只读 | 查看工作台、采集箱和商品详情、上架记录、在线商品、店铺、仓库和销售统计 |
| 运营 | 具备只读权限，还可新增、编辑、删除和上架商品，调价、改库存，处理上架记录，同步商品、仓库和销量 |
| 管理员 | 全部店铺和全部功能，包括账号与权限、角色管理、操作日志、店铺授权、扩展配对、定价与资料、AI 与素材、系统设置 |
| 自定义角色 | 可从采集箱、上架记录、在线商品、仓库、销售统计、订单和财务中选择 20 项权限。所有正式账号都可访问工作台、授权店铺简表、公告和自己的密码设置 |

内置只读账号可查看所属店铺订单，运营还可同步订单和编辑备注。财务权限默认仅授予管理员。详见[运营与备份指南](operations.md)。

### 验证单店调价权限

1. 在「系统设置 → [角色管理](http://127.0.0.1:5000/#/roles)」新增“调价专员”，勾选“修改售价”。系统会自动选中“查看在线商品”。
2. 在「账号与权限」新增账号，选择“调价专员”，在“指定店铺”中勾选东店。选择“全部店铺”会同时授权未来新增店铺和未分配的草稿。
3. 用新账号登录，确认在线商品仅展示东店数据，售价可以修改，库存只能查看。管理员可以在「系统设置 → [操作日志](http://127.0.0.1:5000/#/operation-logs)」按账号、操作、时间和结果查找记录。

### 草稿分配与账号变更

指定店铺的账号在列表、统计、详情和批量操作中使用相同范围。只有一家授权店铺时新建商品自动归入该店，多家时先在顶部选择店铺。管理员可在采集箱勾选商品后点击“分配店铺”，将未归属的草稿交给对应账号。分配不会改写历史上架记录。草稿若关联多家店铺的上架记录或任务，账号必须拥有全部相关店铺的权限才能查看和修改草稿。

点击侧栏底部账号菜单可修改自己的密码。角色或店铺范围变更、停用或改密会立即撤销该账号的所有登录会话和扩展配对码。保存自定义角色会使关联账号退出，删除角色前需要先调整所有关联账号。管理员不能停用自己或修改自己的角色。停用保留业务数据。演示环境仅供浏览，即使登录 admin 也不能管理账号或执行同步和发布。

从 0.0.1 升级前请[备份](upgrade.md)。首次启动自动升级账号表，已有账号保留全部店铺范围。旧版无法登录的运营账号保持停用，请管理员核实后重置密码并启用。

## 配置

[backend/config.py](../backend/config.py) 在正式环境中优先读取进程环境变量，再从 `backend/.env` 补充缺失值。演示模式跳过该文件。首次运行无需复制配置文件。需要自定义时，参考 [backend/.env.example](../backend/.env.example) 只填写要修改的项目，保存后重启后端。

管理端通过 HttpOnly 会话 Cookie 访问业务接口，采集扩展使用单独授权。跨域来源和身份均会校验。旧版配置中若包含通配来源，请移除该配置并重启。店铺凭证在「店铺管理」中录入。

| 变量 | 默认值 | 说明 |
|---|---|---|
| `HOST` | `127.0.0.1` | 监听地址，默认只接受本机连接 |
| `YUN_ERP_DATA_DIR` | 源码版为 `backend/data` | 启动进程前设置为独立的数据根目录，演示环境使用其 `demo` 子目录。此变量在加载 `.env` 前读取 |
| `PORT` | `5000` | 服务端口 |
| `FLASK_DEBUG` | `0` | 调试模式，日常与生产保持 `0` |
| `LOG_STATIC_REQUESTS` | `0` | 默认省略成功的 JS/CSS/字体静态资源日志，排查加载问题时设为 `1` |
| `SECRET_KEY` | 自动生成 | Flask 会话与加密派生根密钥。已有数据时请保留原密钥 |
| `CORS_ALLOWED_ORIGINS` | 本机和扩展后台 | 多个来源用英文逗号分隔 |
| `AI_PROVIDER` | `deepseek` | 可选 `deepseek` 或 `qwen` |
| `DEEPSEEK_API_KEY` | 空 | DeepSeek 密钥（也可在「AI 模型配置」页面配置，数据库优先） |
| `QWEN_API_KEY` | 空 | 通义千问密钥（同上） |
| `OBJECT_STORAGE_TYPE` | `local` | `local` / `qiniu` / `tencent`（也可在「系统设置 → 图片存储」配置，数据库优先） |
| `IMAGE_BASE_URL` | 空 | 本地预览地址。发布请使用可供平台访问的对象存储，不要转发管理端端口 |
| `QINIU_ACCESS_KEY` / `QINIU_SECRET_KEY` / `QINIU_BUCKET` / `QINIU_DOMAIN` | 空 | 七牛云配置（`OBJECT_STORAGE_TYPE=qiniu` 时必填） |
| `TENCENT_SECRET_ID` / `TENCENT_SECRET_KEY` / `TENCENT_BUCKET` | 空 | 腾讯云对象存储密钥与桶名（`OBJECT_STORAGE_TYPE=tencent` 时必填） |
| `TENCENT_REGION` / `TENCENT_ENDPOINT` / `TENCENT_DOMAIN` | 空 | 地域（如 `ap-guangzhou`）/ 上传 Endpoint（轻量对象存储填控制台域名）/ 公网访问域名 |
| `EXCHANGE_RATE_CNY_TO_RUB` | `12.5` | 初始人民币→卢布汇率（入库后由「汇率设置」统一管理） |
| `EXCHANGE_RATE_API_ID` / `EXCHANGE_RATE_API_KEY` | 空 | 启用汇率同步前请配置个人凭证，默认关闭 |
| `PROFIT_MARGIN` | `1.3` | 商品售价换算的利润系数 |
| `OLD_PRICE_RATIO` | `1.2` | 划线价跟随售价系数（默认上浮 20% 向上取两位小数） |
| `OZON_CURRENCY_CODE` | 空（回退 `CNY`） | 店铺合同币种缺失时使用 |
| `OZON_WAREHOUSE_ID` | 空 | 推送库存的默认 Ozon 仓库 ID。用于建品后的库存补推，需属于目标店铺 |
| `OZON_PUBLISH_WORKERS` | `3` | 发布并发线程数 |
| `OZON_IMAGE_WORKERS` | `5` | 图片转存并发线程数 |
| `OZON_API_RPS` | `1` | Ozon API 令牌桶每秒补充的令牌数 |
| `OZON_API_BURST` | `3` | 令牌桶突发容量 |

### 数据与备份

升级前先阅读[升级、校验与回退指南](upgrade.md)，按实际安装方式保留旧程序、配置和数据快照。

- SQLite 数据库位于 `backend/data/yunerp.db`，启用 WAL 模式。启动时会初始化表结构并执行增量迁移。历史 JSON 数据的导入记录保存在 `json_data_migrations`。数据库设置页支持保存和测试 MySQL 连接，业务读写仍使用 SQLite。
- 升级前停止后端，备份 `backend/data/` 下的数据库、本地上传文件、图库和隐藏文件 `.secret_key`。如通过环境变量或 `.env` 设置了 `SECRET_KEY`，请单独安全备份原值。恢复时需要同一密钥才能解密已保存的凭证。云端图片需要另行备份。
- 不要提交 `backend/.env`、密钥、业务数据库或上传文件。调度器、发布队列和状态轮询都在后端进程内运行，部署时使用单进程，避免重复调度。

## 业务说明

### 类目、属性与定时任务

「类目资料」可查询三级类目、属性和字典值。先同步类目树，给商品指定类目后再点「同步在用属性」。全量同步需要逐个商品类型请求不同语言的属性，共用 Ozon API 配额，耗时取决于类目数量和限流设置。

「定时任务」支持手动执行、停止当前任务、编辑 Cron 计划和查看日志。以下自动计划首次安装时均关闭，修改后保存在数据库中。

| 任务 | 默认计划 | 用途 |
| --- | --- | --- |
| `exchange_rate_sync` | 每天 09:00 | 更新人民币兑卢布汇率，查询失败时沿用原值 |
| `category_tree_sync` | 每周一 03:00 | 同步 Ozon 类目树，缓存仍有效时跳过 |
| `category_attrs_sync` | 每天 04:00 | 同步采集箱商品使用的类目属性 |
| `hello_world` | 每小时整点 | 调试示例，可删除和恢复 |

### 定价、汇率与 AI

- 「定价计算器」按系统汇率和 FBO 运费配置反推售价或核算利润。采购成本、国内运费用人民币填写，售价用卢布填写，佣金和利润率按百分数填写。导入的 CEL 运费表供浏览器扩展定价使用。「类目佣金」可导入和检索官方佣金表。
- 「汇率设置」按 `1 CNY = x RUB` 维护。定价和销售统计使用同一汇率，提示版本过期时刷新后重新测算。
- 在「AI 模型配置」设置密钥、服务地址和文案模型。测试连接使用 `/chat/completions`。预览提示词仅在本机替换变量。保存后编辑器和 AI 文案共用该模板，停用自定义模板时使用内置模板。
- [AI 图片](../README.md#ai-工具)和文案使用同一服务商和密钥，图片模型单独填写。文生图需要 `/images/generations`，使用参考图需要 `/images/edits`。参考图可使用公网 PNG、JPEG、WebP 链接，单张不超过 10 MB。每次生成 1 至 4 张，成功的图片会保存到图片库。

### 商品图片与富内容

采集时保留货源图片 URL，预览时可以使用 `/api/image_proxy`。编辑时上传的图片先保存在本地，单图上限 10 MB。发布时后端按存储配置转存所需图片，云端按内容的 SHA-256 值去重。图片库支持查询、上传和复制链接。

商品编辑页分别维护纯文本简介和图文内容。可在可视化编辑器中排版后点击「应用富内容到商品」，再保存商品。提交时简介使用属性 `4191`，结构化图文 JSON 使用属性 `11254`。

### 上架、库存与在线商品

管理员可在「订单管理」按店铺开启订单自动同步，在「在线商品」设置最低售价和最大降幅。顶部铃铛可按类型查看和处理个人提醒。详见[运营与备份指南](operations.md)。

- **编辑草稿**。每件商品在独立页签中打开。可批量填写 SKU 价格、库存和包装信息，核对俄文简介后点击「保存并关闭」。关闭有未保存修改的页签前，系统会请你确认。
- **提交上架**。编辑页支持智能拆分、按 SKU 拆分或合并卡片。采集箱支持批量上架。「上架记录」中的「刷新列表」读取本地列表，单条记录的「复核」会对具备平台信息的记录发起复核。
- **上架复核**。后端约每 60 秒扫描一次处理中任务，对创建后 48 小时内的近期发布任务分阶段复核。收到导入回执后，平台仍可能返回审核错误，详见[发布状态同步](publish-status-sync.md)。
- **建品后补库存**。确认 Ozon 商品 ID 后，后端单独提交库存并回读验证。优先使用商品指定的仓库，其次读取 `OZON_WAREHOUSE_ID`。两者均为空时，只有一个可用仓库才能自动选中。分仓请求中留空表示不修改，填写 `0` 表示清零。
- **在线商品**。在顶部选定店铺，再点击「同步店铺商品」启动全量同步。需要更新某个商品的本地信息时，使用「单条同步」。调价弹窗的「保存并推送 Ozon」会修改线上价格。
- **销售统计**。「查询本地快照」读取已保存的日数据，一次最多查询 366 天。手动同步限定在最近 90 天内，每次最多 31 天。报表按莫斯科日期统计，原始金额为 RUB。所有店铺共用至少 300 秒的同步间隔，遇到 429 后至少等待 900 秒。

## 开发与测试

### 目录结构

```text
backend/
├── app.py                 Flask 入口、静态资源、图片代理与健康检查
├── config.py              环境变量与本地配置
├── db.py / schema.sql     SQLite 初始化、索引和迁移
├── models/                商品、店铺、类目等数据模型
├── routes/                业务接口，统一挂载到 /api
├── services/
│   ├── publish_service.py 发布任务调度与状态复核
│   ├── publish/           图片、属性、SKU、富内容、请求组装和发布后处理
│   └── ...                Ozon API、同步、定价、AI、存储和计划任务
├── templates/             富内容编辑器
└── tests/                 Python unittest 测试
frontend-next/
├── src/
│   ├── api/               请求封装与业务接口
│   ├── router/            页面路由与懒加载
│   ├── layout/            侧栏、店铺切换与多页签
│   ├── stores/            Pinia 全局状态
│   ├── components/        共享组件，如类目选择抽屉
│   └── views/             业务页面
└── dist/                  Vite 构建产物，不入库
extension/                 Manifest V3 扩展和浏览器测试
docs/                      专题说明与历史设计记录
```

### 前端热更新

安装依赖后保持 Flask 运行，另开终端在仓库根目录执行以下命令。Windows PowerShell 可将 `npm` 换成 `npm.cmd`。

```bash
npm --prefix frontend-next run dev
```

打开 [Vite 开发页](http://127.0.0.1:5173/)。[vite.config.ts](../frontend-next/vite.config.ts) 将 `/api` 代理到 `http://127.0.0.1:5000`。后端端口变化时需同步修改代理目标。本地上传图片通过 `/uploads/` 代理预览。

### 验证命令

```bash
# 前端词条校验、类型检查与生产构建
npm --prefix frontend-next run test:i18n
npm --prefix frontend-next run typecheck
npm --prefix frontend-next run build

# 后端测试，先激活仓库的虚拟环境
python -m unittest discover -s backend/tests -p "test_*.py" -v

# 可选的前端交互测试，先完成上面的生产构建
python -m pip install playwright
python -m playwright install chromium
python frontend-next/tests/erp_browser.py
python frontend-next/tests/demo_browser.py
python frontend-next/tests/permissions_browser.py
python frontend-next/tests/ai_browser.py
```

在 Windows PowerShell 中先运行 `$env:PYTHONUTF8 = "1"`，让测试和子进程统一用 UTF-8 读写。可用 `.\.venv\Scripts\python.exe` 替换上面的 `python`，macOS / Linux 使用 `.venv/bin/python`。单独检查 Flask 静态资源服务时，将匹配模式改为 `"test_static_assets.py"`。

[前端交互测试](../frontend-next/tests/erp_browser.py) 使用模拟接口验证多页签保存、列表请求次数、分仓库存和定价。测试不连接真实店铺。已有 Chromium 时可设置 `PLAYWRIGHT_CHROMIUM_EXECUTABLE` 指向浏览器可执行文件，跳过浏览器安装。

[演示回归测试](../frontend-next/tests/demo_browser.py) 使用临时数据库检查管理员初始化、采集箱、模拟上架记录，以及禁止配对和提交上架的限制。可选的供应商工作簿测试分别读取环境变量 `CEL_TEST_WORKBOOK` 和 `COMMISSION_TEST_WORKBOOK` 指定的文件，未设置时跳过。

[权限回归测试](../frontend-next/tests/permissions_browser.py) 使用临时数据库和独立浏览器会话，检查账号创建、店铺分配、自定义角色、日志查询、受限页面直链、停用与启用、改密及配对撤销。

[AI 回归测试](../frontend-next/tests/ai_browser.py) 使用临时数据库和模拟模型响应，验证连接测试、提示词预览、自定义文案、草稿确认、类目保存和图片入库。无需配置真实密钥，不产生模型费用。

[扩展定价回归测试](../extension/tests/pricing.browser.cjs) 使用 Node 版 Playwright、Chromium 和已构建的前端。默认使用项目的 `.venv`，可通过 `YUN_ERP_TEST_PYTHON`、`PLAYWRIGHT_MODULE` 和 `PLAYWRIGHT_CHROMIUM_EXECUTABLE` 指定 Python、模块与浏览器路径。

```powershell
node --test --test-concurrency=1 extension/tests/*.browser.cjs
```

### 从 Actions 下载开发构建

从本项目 `main` 的成功 [Actions 构建](https://github.com/Jason-24/yun-erp-community/actions/workflows/ci.yml) 下载 `YunERP-Windows-x64-bundle`。解压外层附件，按[校验指南](upgrade.md#校验-windows-便携包)核对内层 ZIP 的 SHA-256 和构建摘要，再将内层 ZIP 完整解压到新目录。

### 构建 Windows 便携包

在 Windows 上完成前端构建，激活已安装后端依赖的虚拟环境后，可自行构建和验证便携包。构建脚本在 `outputs/` 生成 `YunERP-Windows-x64.zip` 和同名的 `.zip.sha256` 文件。检查脚本在解压前校验包内容，再启动两个隔离环境进行测试。

```powershell
python -m pip install "pyinstaller>=6.11,<7"
python scripts/build_windows.py
python scripts/check_windows.py
```

## 常用接口

业务路由在 [backend/routes/__init__.py](../backend/routes/__init__.py) 注册，健康检查、图片代理、上传和富内容编辑器由 [backend/app.py](../backend/app.py) 提供。前端调用集中在 [erp.ts](../frontend-next/src/api/erp.ts)，请求封装见 [client.ts](../frontend-next/src/api/client.ts)。

| 操作 | 接口 | 说明 |
| --- | --- | --- |
| 采集商品 | `POST /api/products/collect` | 提交商品对象，必填 `title`，保存返回的 `data.id` |
| 分页查询商品 | `GET /api/products?page=1&pageSize=30&summary=1` | 摘要模式只返回列表字段、首张图片和 `skuCount`，省略 `summary` 可获取完整商品数据 |
| 查询或更新商品 | `GET /api/products/<product_id>`、`PUT /api/products/<product_id>` | 使用 ERP 商品 ID |
| 同步在用属性 | `POST /api/categories/attributes/sync` | 请求体为 `{"only_used":true}` |
| 提交上架 | `POST /api/publish` | 传入 `productIds` 数组和目标 `storeId`，检查返回的 `tasks` 与 `failedCount` |
| 跟踪发布 | `GET /api/publish/<task_id>/status` | 任务 ID 取自提交响应的 `data.taskIds` |
| 复核上架记录 | `POST /api/publish-records/<record_id>/refresh` | 使用上架记录 ID，可通过响应的 `localOnly` 判断是否只读取了本地状态 |
| 同步在线商品 | `POST /api/online-products/sync` | 传入 `storeId`，通过 `GET /api/online-products/sync-runs` 查看进度 |
| 仓库与销售 | `GET /api/warehouses`、`GET /api/sales/stats` | 查询本地数据，主动同步分别调用 `POST /api/warehouses/sync` 和 `POST /api/sales/sync` |
| 定时任务 | `GET /api/jobs`、`GET /api/jobs/<job_id>/logs` | 查询计划和执行日志 |

健康检查可以直接访问。业务接口需要已登录的会话，或在 `Authorization` 请求头中提供登录接口返回的 Bearer 令牌。`X-API-Token` 仅用于扩展配对码。登录与 `GET /api/user/info` 返回当前账号和功能权限，后端对每次请求重新鉴权。会话失效返回 401，权限不足返回 403。不要将令牌写入源码、日志、URL 或截图。

管理员可通过 `GET /api/roles` 获取自定义角色、授权项和依赖关系。创建或修改账号时，`role` 使用内置角色名或角色返回的 `custom:<id>`。`storeIds` 填本地店铺主键 `stores.id` 数组，`[]` 表示无店铺，`null` 表示全部。在线商品、仓库和销售统计使用本地主键，采集和上架使用平台店铺编号 `stores.store_id`。详见[权限清单](../backend/routes/access_policy.py)和[店铺校验](../backend/utils/store_scope.py)。

```bash
curl http://127.0.0.1:5000/api/health
```

<details>
<summary>按业务查找后端路由源码</summary>

| 业务 | 路由文件 |
| --- | --- |
| 工作台与账号 | [工作台](../backend/routes/dashboard_routes.py)、[公告](../backend/routes/notice_routes.py)、[账号和角色](../backend/routes/auth_routes.py)、[店铺](../backend/routes/store_routes.py)、[操作日志](../backend/routes/audit_routes.py) |
| 采集与上架 | [商品](../backend/routes/product_routes.py)、[选品规则](../backend/routes/selection_routes.py)、[收藏](../backend/routes/favorite_routes.py)、[发布任务](../backend/routes/publish_routes.py)、[上架记录](../backend/routes/publish_record_routes.py) |
| 平台数据 | [在线商品与仓库](../backend/routes/online_product_routes.py)、[销售统计](../backend/routes/sales_routes.py)、[类目与属性](../backend/routes/category_routes.py)、[Ozon 资料](../backend/routes/ozon_data_routes.py) |
| 定价 | [售价与利润](../backend/routes/pricing_routes.py)、[CEL 运费](../backend/routes/cel_pricing_routes.py)、[类目佣金](../backend/routes/commission_routes.py)、[汇率](../backend/routes/exchange_rate_routes.py) |
| AI 与图片 | [模型与提示词](../backend/routes/model_routes.py)、[图库与图片生成](../backend/routes/gallery_routes.py)、[水印](../backend/routes/watermark_routes.py) |
| 系统设置 | [定时任务](../backend/routes/job_routes.py)、[图片存储](../backend/routes/storage_config_routes.py)、[数据库](../backend/routes/database_config_routes.py) |

</details>

## 常见问题

| 现象 | 排查方法 |
| --- | --- |
| 安装提示源码无法编译 | 运行 `python scripts/check_release.py` 确认提交中的文件可读，向维护者索取可分发的源码。 |
| 工作台提示会话过期 | 重新登录。若仅提示 Ozon 凭证缺失或失效，请管理员在「店铺管理」检查授权，工作台会保留登录状态。 |
| 返回 403 | 检查是否使用本机地址、是否在只读演示中操作，以及账号角色、店铺范围和扩展授权。 |
| 5000 端口只显示 API 说明，或前端修改未生效 | 在根目录执行 `npm --prefix frontend-next run build`，确认生成 `frontend-next/dist/index.html` 后刷新。开发时可使用 5173 端口。 |
| 后端代码或配置修改未生效 | 默认关闭热重载，重启 `backend/app.py`。排查静态资源加载时可以临时设置 `LOG_STATIC_REQUESTS=1`。 |
| 采集扩展没有响应或提示 401 | 检查健康接口和扩展中的后端地址。配对失效时重新生成配对码并在扩展选项中保存。修改扩展后需在浏览器扩展管理页重新加载，再刷新商品页。 |
| 反推售价提示目标利润率和费率过高 | 核对平台佣金、广告费用和目标利润率。页面中 25% 填 `25`，直接调用[定价接口](../backend/routes/pricing_routes.py) 时传 `targetMargin: 0.25`。 |
| 修改仓库库存后，列表总数与填写数量不同 | 点击[在线商品](../frontend-next/src/views/OnlineProductsView.vue)的库存数字，选择仓库并填写该仓的目标数量。留空无法提交，填 `0` 会清空该仓。列表显示各仓的回读总量，尚未确认时请稍后重新打开核对。 |
| Ozon 拉取图片失败 | 检查生成的图片 URL 能否从外网访问。核对独立对象存储的域名及读取权限，切勿公开工作台端口。 |
| Ozon 返回 429 | 等待冷却结束，错开类目同步、商品同步与批量发布。必要时降低 `OZON_API_RPS`。 |
| 升级后无法解密店铺或 AI 密钥 | 核对环境变量、`backend/.env` 和 `backend/data/.secret_key`，恢复原来的 `SECRET_KEY`。原值丢失时需重新录入凭证。 |

## 专题文档

部分专题记录了旧版界面和历史设计。当前页面入口请以[页面导航](#页面导航)为准。

| 文档 | 内容 |
|---|---|
| [docs/界面与导航设计.md](界面与导航设计.md) | 导航信息架构与页面布局规范 |
| [docs/theme-contrast.md](theme-contrast.md) | 主题配色与对比度规范 |
| [docs/attribute-editor-design.md](attribute-editor-design.md) | 商品属性编辑规范（用户流程与交互） |
| [docs/collect-editor-fixes.md](collect-editor-fixes.md) | 采集箱编辑与发布完整性修复记录 |
| [docs/cel-pricing-design.md](cel-pricing-design.md) | CEL 物流与定价工具设计 |
| [docs/calculator-commission.md](calculator-commission.md) | 定价器自动佣金方案（Ozon 中国跨境 RFBS / FBP 官方 Excel） |
| [docs/commissions.md](commissions.md) | 类目佣金表（搜索、过滤、履约方案切换） |
| [docs/exchange-rate.md](exchange-rate.md) | 系统统一汇率（`1 CNY = x RUB`，手动 + 定时查询） |
| [docs/extension-pricing-confirmation.md](extension-pricing-confirmation.md) | 插件定价确认保存（3.0.5–3.0.7，写回采集箱与币种切换） |
| [docs/publish-status-sync.md](publish-status-sync.md) | 上架任务、SKU 图片权威集、库存恢复与 48h 状态复核机制 |
| [docs/online-product-sync.md](online-product-sync.md) | 在线商品同步、本地编辑草稿、诊断原因与仓库库存 |
| [docs/sales-statistics.md](sales-statistics.md) | 销售统计（按天入库、历史查询与限流冷却） |
| [docs/image-library-management.md](image-library-management.md) | 图片库批量管理（本地 / 远程与来源筛选） |
| [docs/attribute-sync-speed.md](attribute-sync-speed.md) | 类目属性同步提速（每线程 Session 复用，不改限流策略） |
| [docs/job-execution.md](job-execution.md) | 定时任务的执行、协作停止与自动计划 |
| [docs/backend-performance.md](backend-performance.md) | Python 后端读取聚合、索引与密钥派生性能优化 |
| [docs/frontend-performance.md](frontend-performance.md) | 历史前端性能优化记录与静态资源条件缓存 |
| [docs/字典数据整理报告.md](字典数据整理报告.md) | Ozon 类目属性与字典数据整理结论（数据量为快照） |
