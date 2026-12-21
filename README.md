<!-- Modified by Yun-ERP maintainers for the local, authenticated community edition. -->
# Yun-ERP 社区版

[下载 0.0.1 预发布版](https://github.com/Jason-24/yun-erp-community/releases/tag/0.0.1) · [Windows 便携包](#windows-便携包) · [采集扩展](#加载采集扩展可选) · [升级与回退](docs/upgrade.md)

Yun-ERP 面向 Ozon 跨境卖家。你可以通过浏览器扩展采集商品，在采集箱里整理类目、属性、图片和 SKU，再按店铺提交上架，跟踪审核结果、库存与销售数据。

前端使用 Vue 3、TypeScript、Vite、Element Plus 和 Pinia。后端使用 Flask、SQLite 和 APScheduler。Flask 可以直接提供构建后的前端页面。

[快速开始](#快速开始) · [安全说明](SECURITY.md) · [贡献指南](CONTRIBUTING.md) · [首次上架](#首次上架) · [页面导航](#页面导航) · [配置](#配置) · [业务说明](#业务说明) · [开发与测试](#开发与测试) · [常用接口](#常用接口) · [常见问题](#常见问题) · [专题文档](#专题文档)

![Yun-ERP 工作台，展示今日采集、待上架商品、发布异常和最近操作](docs/screenshots/dashboard.webp)

*工作台汇总各店铺的采集和上架情况。本文截图均使用示例数据。*

## 快速开始

Windows 用户可以直接使用[便携包](#windows-便携包)。从源码运行需要 Python 3.10+、Node.js 20+ 和 npm。所有命令从项目根目录运行。Windows 可用 `py -3` 代替 `python`，macOS 和 Linux 常用 `python3`。

### 先用演示数据体验

```sh
python scripts/setup.py --demo
```

安装脚本会检查 Python 源码、创建 `.venv`、安装后端依赖、按锁文件安装前端依赖并构建页面。首次安装需要联网。脚本不会写入正式店铺数据或替换已有的 `.env`。

在 [演示工作台](http://127.0.0.1:5001/#/home) 为演示账号 `admin` 设置独立密码。打开 [采集箱](http://127.0.0.1:5001/#/collect) 查看 5 个虚构商品，进入 [上架记录](http://127.0.0.1:5001/#/publish) 查看一条模拟审核失败记录。演示模式只供浏览，不启动定时任务或发布轮询，写操作和未开放的功能会返回 403。数据在 `backend/data/demo/`，重启不会重复插入。按 Ctrl+C 停止。

### 启动正式本地服务

| 要做的事 | 命令 |
| --- | --- |
| 首次安装并启动 | `python scripts/setup.py` |
| 已安装，只启动 | `python scripts/setup.py --start` |
| 只安装和构建 | `python scripts/setup.py --install-only` |
| 再次进入演示 | `python scripts/setup.py --start --demo` |

打开 [工作台](http://127.0.0.1:5000/#/home)。首次启动在本机为 `admin` 设置至少 8 位密码，请勿使用店铺密码。已有管理员时使用原密码。服务重启后需重新登录。安装演示版后可直接使用 `--start`，两个环境的账号和数据库相互独立。

[健康检查](http://127.0.0.1:5000/api/health) 应返回 `code: 200` 和 `data.service: "yun-erp-api"`。若只看到接口说明，请重建前端。更新代码后可重新执行安装命令。

> 本项目只面向本机使用。不要公开管理端、上传目录或业务接口。首次连接真实店铺前请阅读 [安全说明](SECURITY.md)。

### Windows 便携包

从 [Releases](https://github.com/Jason-24/yun-erp-community/releases) 下载同一版本的 Windows ZIP（如 `YunERP-0.0.1-Windows-x64.zip`）和同名的 `.zip.sha256` 校验文件。按[校验指南](docs/upgrade.md#校验-windows-便携包)检查后，完整解压到新目录。便携包已包含采集扩展。

#### 从 Actions 下载开发构建

从本项目 `main` 的成功 [Actions 构建](https://github.com/Jason-24/yun-erp-community/actions/workflows/ci.yml) 下载 `YunERP-Windows-x64-bundle`。解压外层附件，按[校验指南](docs/upgrade.md#校验-windows-便携包)核对内层 ZIP 的 SHA-256 和构建摘要，再将内层 ZIP 完整解压到新目录。

#### 启动工作台

在包含 `YunERP.exe` 和 `_internal` 的目录双击 `Start-Demo.cmd` 查看只读演示，或双击 `Start-ERP.cmd` 使用正式工作台。两个环境首次进入时分别设置管理员密码。关闭服务前在终端按 Ctrl+C。

便携包默认把数据保存在 `%LOCALAPPDATA%\Yun-ERP\data`，演示数据在其 `demo` 子目录。升级前先停服，备份整个数据目录，包括 `.secret_key`。便携包不会自动迁移源码版的数据。

### Linux 本机运行 Docker Compose

使用支持主机网络的 Linux Docker Engine。容器共享主机网络，服务仅监听本机回环地址，保留管理员登录和扩展配对校验。请确保对应端口空闲，在本机浏览器访问。

```sh
# 只读演示，端口 5001
docker compose --profile demo up --build -d demo
# 正式工作台，端口 5000
docker compose up --build -d erp
# 停止两个服务并保留数据
docker compose --profile demo down
```

两个服务分别使用 `demo-data` 和 `erp-data` 命名卷。不要给停止命令添加 `--volumes`，否则会删除数据。

### 账号与权限

管理员在正式工作台的「系统设置 → [账号与权限](http://127.0.0.1:5000/#/accounts)」新增账号、调整角色、停用或启用账号、重置他人密码。所有账号都在本机使用。角色决定可用的功能，店铺范围决定可访问的业务数据。新建账号默认只读，未选店铺时无法访问店铺业务数据。

| 角色 | 可以使用的功能 |
| --- | --- |
| 只读 | 查看工作台、采集箱和商品详情、上架记录、在线商品、店铺、仓库和销售统计 |
| 运营 | 具备只读权限，还可新增、编辑、删除和上架商品，调价、改库存，处理上架记录，同步商品、仓库和销量 |
| 管理员 | 全部店铺和全部功能，包括账号与权限、角色管理、操作日志、店铺授权、扩展配对、定价与资料、AI 与素材、系统设置 |
| 自定义角色 | 可从采集箱、上架记录、在线商品、仓库、销售统计中选择 15 项业务权限。所有正式账号都可访问工作台、授权店铺简表、公告和自己的密码设置 |

例如，创建一个只能给东店调价的账号。

1. 在「系统设置 → [角色管理](http://127.0.0.1:5000/#/roles)」新增“调价专员”，勾选“修改售价”。系统会自动选中“查看在线商品”。
2. 在「账号与权限」新增账号，选择“调价专员”，在“指定店铺”中勾选东店。选择“全部店铺”会同时授权未来新增店铺和未分配的草稿。
3. 用新账号登录，确认在线商品仅展示东店数据，售价可以修改，库存只能查看。管理员可以在「系统设置 → [操作日志](http://127.0.0.1:5000/#/operation-logs)」按账号、操作、时间和结果查找记录。

指定店铺的账号在列表、统计、详情和批量操作中使用相同范围。只有一家授权店铺时新建商品自动归入该店，多家时先在顶部选择店铺。管理员可在采集箱勾选商品后点击“分配店铺”，将未归属的草稿交给对应账号。分配不会改写历史上架记录。草稿若关联多家店铺的上架记录或任务，账号必须拥有全部相关店铺的权限才能查看和修改草稿。

点击侧栏底部账号菜单可修改自己的密码。角色或店铺范围变更、停用或改密会立即撤销该账号的所有登录会话和扩展配对码。保存自定义角色会使关联账号退出，删除角色前需要先调整所有关联账号。管理员不能停用自己或修改自己的角色。停用保留业务数据。演示环境仅供浏览，即使登录 admin 也不能管理账号或执行同步和发布。

从旧版升级前请[备份](docs/upgrade.md)。首次启动自动升级账号表，已有账号保留全部店铺范围。旧版无法登录的运营账号保持停用，请管理员核实后重置密码并启用。

### 加载采集扩展（可选）

1. 在 Chrome 的 `chrome://extensions/` 或 Edge 的 `edge://extensions/` 打开开发者模式，选择「加载已解压的扩展程序」。使用源码或 Windows 便携包时选中 [extension/](extension/) 目录。单独下载 `YunERP-Extension-0.0.1.zip` 时，先校验并解压，再选中包含 `manifest.json` 的目录。
2. 用管理员账号登录正式工作台，在顶栏点击「扩展配对 → 生成新配对码」，复制配对码。演示模式不允许配对。
3. 打开扩展选项，填写本机地址（localhost 或 127.0.0.1，默认 `http://localhost:5000`）和配对码，点击「测试连接」再保存。刷新已打开的商品页。
4. 打开有权采集的商品页面，在侧栏采集或测算价格，详见[定价说明](docs/extension-pricing-confirmation.md)。扩展支持的站点及权限见 [manifest.json](extension/manifest.json)。

配对码允许提交发布，请妥善保管。点击「扩展配对 → 撤销配对」可让当前账号的配对码失效并保持工作台登录。重新生成、退出工作台、服务重启或 24 小时到期后，旧码也会失效。浏览器关闭后会清除本地配对码。新版已移除批量读取和上传卖家登录 Cookie 的功能。

## 首次上架

1. **授权店铺**。在「店铺管理 → 添加店铺」录入别名、Client-Id 和 Api-Key，保存后点击「验权」。在顶部选中目标店铺，在「仓库管理」点击「从 Ozon 同步仓库」。
2. **准备类目和图片**。在「类目资料」点击「同步类目树」，到「定时任务」查看执行记录。在「图片存储」配置 Ozon 可访问的图片地址。仅本机可见的地址无法用于平台抓图。
3. **创建商品**。通过扩展采集后在「采集箱」点击「编辑」，或点击顶部「新建商品」手动录入。每件商品在独立页签中打开。
4. **检查待完善项**。点击编辑页顶部的提示，定位到类目、标题、必填属性、SKU 售价、重量或图片。核对包装尺寸（mm）、重量（g）、库存和俄文简介。多个 SKU 可以批量填写价格、库存及包装信息。

   ![商品编辑页的 SKU 与图片选项卡，展示各规格的售价、库存、重量和包装尺寸](docs/screenshots/product-editor.webp)

   *示例中，顶部提示还缺两项必填属性。最后一行的红框标出了需要补填重量的 SKU。*

5. **选择保存方式**。按 `Ctrl+S`（macOS 用 `⌘S`）暂存当前商品，或点击「保存并关闭」。关闭有未保存修改的商品页签前，系统会请你确认。准备好发布后，选择「保存并上架」，核对目标店铺、币种和发布模式（智能拆分、按 SKU 拆分或合并卡片），再点击「立即提交」。采集箱也支持批量上架。
6. **确认结果**。在「上架记录」查看异步任务。顶部「刷新列表」重新读取本地列表，单条记录的「复核」会对具备平台信息的记录发起复核。提交成功仅表示任务已受理，仍需检查平台审核结果和库存回读。

## 页面导航

[Vue Router](frontend-next/src/router/index.ts) 使用 Hash 路由，根路径默认跳转到 `#/home`。例如，访问 `http://127.0.0.1:5000/#/collect` 可直接打开采集箱。

| 导航分组 | 页面与路径 |
| --- | --- |
| 核心运营 | 工作台 `#/home`、采集箱 `#/collect`、编辑商品 `#/collect/edit/:id`、上架记录 `#/publish`、在线商品 `#/online-products` |
| 店铺与数据 | 店铺管理 `#/store-manage`、仓库管理 `#/warehouses`、销售统计 `#/sales` |
| 定价与资料 | 定价计算器 `#/calculator`、类目佣金 `#/commissions`、汇率设置 `#/exchange-rate`、类目资料 `#/ozon-data` |
| AI 与素材 | AI 文案 `#/ai-write`、AI 图片 `#/ai-image`、图片库 `#/gallery` |
| 系统设置 | 账号与权限 `#/accounts`、角色管理 `#/roles`、操作日志 `#/operation-logs`、定时任务 `#/jobs`、AI 模型配置 `#/model-manage`、图片存储 `#/settings`、数据库设置 `#/database-settings` |

编辑页的 `:id` 使用 ERP 商品 ID，即采集接口返回的 `data.id`。同一商品的货源平台编号保存在 `productId`。顶部页签上的圆点表示有未保存的更改。

## 配置

[backend/config.py](backend/config.py) 优先读取进程环境变量，再从 `backend/.env` 补充缺失值。首次运行无需复制配置文件。需要自定义时，参考 [backend/.env.example](backend/.env.example) 只填写要修改的项目，保存后重启后端。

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

升级前先阅读[升级、校验与回退指南](docs/upgrade.md)，按实际安装方式保留旧程序、配置和数据快照。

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
- 在「AI 模型配置」设置密钥、服务地址和提示词，测试连接后再用于类目匹配或文案生成。AI 图片还要求服务支持 `/images/generations`，生成结果保存到图片库。

### 商品图片与富内容

采集时保留货源图片 URL，预览时可以使用 `/api/image_proxy`。编辑时上传的图片先保存在本地，单图上限 10 MB。发布时后端按存储配置转存所需图片，云端按内容的 SHA-256 值去重。图片库支持查询、上传和复制链接。

商品编辑页分别维护纯文本简介和图文内容。可在可视化编辑器中排版后点击「应用富内容到商品」，再保存商品。提交时简介使用属性 `4191`，结构化图文 JSON 使用属性 `11254`。

### 上架、库存与在线商品

- **上架复核**。后端约每 60 秒扫描一次处理中任务，对创建后 48 小时内的近期发布任务分阶段复核。收到导入回执后，平台仍可能返回审核错误，详见[发布状态同步](docs/publish-status-sync.md)。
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

打开 [Vite 开发页](http://127.0.0.1:5173/)。[vite.config.ts](frontend-next/vite.config.ts) 将 `/api` 代理到 `http://127.0.0.1:5000`。后端端口变化时需同步修改代理目标。本地上传图片通过 `/uploads/` 代理预览。

### 验证命令

```bash
# 前端类型检查与生产构建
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
```

在 Windows PowerShell 中先运行 `$env:PYTHONUTF8 = "1"`，让测试和子进程统一用 UTF-8 读写。可用 `.\.venv\Scripts\python.exe` 替换上面的 `python`，macOS / Linux 使用 `.venv/bin/python`。单独检查 Flask 静态资源服务时，将匹配模式改为 `"test_static_assets.py"`。

[前端交互测试](frontend-next/tests/erp_browser.py) 使用模拟接口验证多页签保存、列表请求次数、分仓库存和定价。测试不连接真实店铺。已有 Chromium 时可设置 `PLAYWRIGHT_CHROMIUM_EXECUTABLE` 指向浏览器可执行文件，跳过浏览器安装。

[演示回归测试](frontend-next/tests/demo_browser.py) 使用临时数据库检查管理员初始化、采集箱、模拟上架记录，以及禁止配对和提交上架的限制。可选的供应商工作簿测试分别读取环境变量 `CEL_TEST_WORKBOOK` 和 `COMMISSION_TEST_WORKBOOK` 指定的文件，未设置时跳过。

[权限回归测试](frontend-next/tests/permissions_browser.py) 使用临时数据库和独立浏览器会话，检查账号创建、店铺分配、自定义角色、日志查询、受限页面直链、停用与启用、改密及配对撤销。

[扩展定价回归测试](extension/tests/pricing.browser.cjs) 使用 Node 版 Playwright、Chromium 和已构建的前端。默认使用项目的 `.venv`，可通过 `YUN_ERP_TEST_PYTHON`、`PLAYWRIGHT_MODULE` 和 `PLAYWRIGHT_CHROMIUM_EXECUTABLE` 指定 Python、模块与浏览器路径。

```powershell
node --test --test-concurrency=1 extension/tests/*.browser.cjs
```

在 Windows 上完成前端构建，激活已安装后端依赖的虚拟环境后，可自行构建和验证便携包。构建脚本在 `outputs/` 生成 `YunERP-Windows-x64.zip` 和同名的 `.zip.sha256` 文件。检查脚本在解压前校验包内容，再启动两个隔离环境进行测试。

```powershell
python -m pip install "pyinstaller>=6.11,<7"
python scripts/build_windows.py
python scripts/check_windows.py
```

## 常用接口

业务路由在 [backend/routes/__init__.py](backend/routes/__init__.py) 注册，健康检查、图片代理、上传和富内容编辑器由 [backend/app.py](backend/app.py) 提供。前端调用集中在 [erp.ts](frontend-next/src/api/erp.ts)，请求封装见 [client.ts](frontend-next/src/api/client.ts)。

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

管理员可通过 `GET /api/roles` 获取自定义角色、授权项和依赖关系。创建或修改账号时，`role` 使用内置角色名或角色返回的 `custom:<id>`。`storeIds` 填本地店铺主键 `stores.id` 数组，`[]` 表示无店铺，`null` 表示全部。在线商品、仓库和销售统计使用本地主键，采集和上架使用平台店铺编号 `stores.store_id`。详见[权限清单](backend/routes/access_policy.py)和[店铺校验](backend/utils/store_scope.py)。

```bash
curl http://127.0.0.1:5000/api/health
```

<details>
<summary>按业务查找后端路由源码</summary>

| 业务 | 路由文件 |
| --- | --- |
| 工作台与账号 | [工作台](backend/routes/dashboard_routes.py)、[公告](backend/routes/notice_routes.py)、[账号和角色](backend/routes/auth_routes.py)、[店铺](backend/routes/store_routes.py)、[操作日志](backend/routes/audit_routes.py) |
| 采集与上架 | [商品](backend/routes/product_routes.py)、[选品规则](backend/routes/selection_routes.py)、[收藏](backend/routes/favorite_routes.py)、[发布任务](backend/routes/publish_routes.py)、[上架记录](backend/routes/publish_record_routes.py) |
| 平台数据 | [在线商品与仓库](backend/routes/online_product_routes.py)、[销售统计](backend/routes/sales_routes.py)、[类目与属性](backend/routes/category_routes.py)、[Ozon 资料](backend/routes/ozon_data_routes.py) |
| 定价 | [售价与利润](backend/routes/pricing_routes.py)、[CEL 运费](backend/routes/cel_pricing_routes.py)、[类目佣金](backend/routes/commission_routes.py)、[汇率](backend/routes/exchange_rate_routes.py) |
| AI 与图片 | [模型与提示词](backend/routes/model_routes.py)、[图库与图片生成](backend/routes/gallery_routes.py)、[水印](backend/routes/watermark_routes.py) |
| 系统设置 | [定时任务](backend/routes/job_routes.py)、[图片存储](backend/routes/storage_config_routes.py)、[数据库](backend/routes/database_config_routes.py) |

</details>

## 常见问题

| 现象 | 排查方法 |
| --- | --- |
| 安装提示源码无法编译 | 运行 `python scripts/check_release.py` 确认提交中的文件可读，向维护者索取可分发的源码。 |
| 登录过期或扩展提示 401 | 重新登录，生成新配对码，保存后刷新商品页。 |
| 返回 403 | 检查是否在演示环境执行写操作，是否使用本机地址，扩展是否已配对。 |
| 5000 端口只显示 API 说明，或前端修改未生效 | 在根目录执行 `npm --prefix frontend-next run build`，确认生成 `frontend-next/dist/index.html` 后刷新。开发时可使用 5173 端口。 |
| 后端代码或配置修改未生效 | 默认关闭热重载，重启 `backend/app.py`。排查静态资源加载时可以临时设置 `LOG_STATIC_REQUESTS=1`。 |
| 采集扩展没有响应 | 检查健康接口和扩展中的后端地址。修改扩展后需在浏览器扩展管理页重新加载，再刷新商品页。 |
| 反推售价提示目标利润率和费率过高 | 核对平台佣金、广告费用和目标利润率。页面中 25% 填 `25`，直接调用[定价接口](backend/routes/pricing_routes.py) 时传 `targetMargin: 0.25`。 |
| 修改仓库库存后，列表总数与填写数量不同 | 点击[在线商品](frontend-next/src/views/OnlineProductsView.vue)的库存数字，选择仓库并填写该仓的目标数量。留空无法提交，填 `0` 会清空该仓。列表显示各仓的回读总量，尚未确认时请稍后重新打开核对。 |
| Ozon 拉取图片失败 | 检查生成的图片 URL 能否从外网访问。本地模式检查 `IMAGE_BASE_URL`，对象存储检查域名及读取权限。 |
| Ozon 返回 429 | 等待冷却结束，错开类目同步、商品同步与批量发布。必要时降低 `OZON_API_RPS`。 |
| 升级后无法解密店铺或 AI 密钥 | 核对环境变量、`backend/.env` 和 `backend/data/.secret_key`，恢复原来的 `SECRET_KEY`。原值丢失时需重新录入凭证。 |

## 专题文档

部分专题记录了旧版界面和历史设计。当前页面入口请以[页面导航](#页面导航)为准。

| 文档 | 内容 |
|---|---|
| [docs/界面与导航设计.md](docs/界面与导航设计.md) | 导航信息架构与页面布局规范 |
| [docs/theme-contrast.md](docs/theme-contrast.md) | 主题配色与对比度规范 |
| [docs/attribute-editor-design.md](docs/attribute-editor-design.md) | 商品属性编辑规范（用户流程与交互） |
| [docs/collect-editor-fixes.md](docs/collect-editor-fixes.md) | 采集箱编辑与发布完整性修复记录 |
| [docs/cel-pricing-design.md](docs/cel-pricing-design.md) | CEL 物流与定价工具设计 |
| [docs/calculator-commission.md](docs/calculator-commission.md) | 定价器自动佣金方案（Ozon 中国跨境 RFBS / FBP 官方 Excel） |
| [docs/commissions.md](docs/commissions.md) | 类目佣金表（搜索、过滤、履约方案切换） |
| [docs/exchange-rate.md](docs/exchange-rate.md) | 系统统一汇率（`1 CNY = x RUB`，手动 + 定时查询） |
| [docs/extension-pricing-confirmation.md](docs/extension-pricing-confirmation.md) | 插件定价确认保存（3.0.5–3.0.7，写回采集箱与币种切换） |
| [docs/publish-status-sync.md](docs/publish-status-sync.md) | 上架任务、SKU 图片权威集、库存恢复与 48h 状态复核机制 |
| [docs/online-product-sync.md](docs/online-product-sync.md) | 在线商品同步、本地编辑草稿、诊断原因与仓库库存 |
| [docs/sales-statistics.md](docs/sales-statistics.md) | 销售统计（按天入库、历史查询与限流冷却） |
| [docs/image-library-management.md](docs/image-library-management.md) | 图片库批量管理（本地 / 远程与来源筛选） |
| [docs/attribute-sync-speed.md](docs/attribute-sync-speed.md) | 类目属性同步提速（每线程 Session 复用，不改限流策略） |
| [docs/job-execution.md](docs/job-execution.md) | 定时任务的执行、协作停止与自动计划 |
| [docs/backend-performance.md](docs/backend-performance.md) | Python 后端读取聚合、索引与密钥派生性能优化 |
| [docs/frontend-performance.md](docs/frontend-performance.md) | 历史前端性能优化记录与静态资源条件缓存 |
| [docs/字典数据整理报告.md](docs/字典数据整理报告.md) | Ozon 类目属性与字典数据整理结论（数据量为快照） |

---

## 参与项目

查看[路线图](ROADMAP.md)了解当前能力和待讨论的方向，升级前可查阅[变更记录](CHANGELOG.md)。遇到问题或希望改进某个流程，请使用[反馈与建议](CONTRIBUTING.md#反馈与建议)中的对应表单。

提交前请阅读[贡献指南](CONTRIBUTING.md)，使用模拟数据测试。安全问题请参阅[安全说明](SECURITY.md)。接口支持范围和依赖的服务由各平台决定，本项目不隶属于 Ozon。

## 许可证

项目采用 [Apache License 2.0](LICENSE)。历史贡献和修改说明见 [NOTICE](NOTICE)。[第三方声明](THIRD_PARTY_NOTICES.md)列出了前端、扩展和 Windows 包的许可来源。平台商标、第三方服务和用户导入的商品素材由对应权利人管理。
