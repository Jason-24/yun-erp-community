<!-- Modified by Yun-ERP maintainers for the local, authenticated community edition. -->
# Yun-ERP 社区版

**简体中文** · [English](README.en.md) · [Русский](README.ru.md)　｜　[下载 0.2.1](https://github.com/Jason-24/yun-erp-community/releases/tag/v0.2.1) · [更新记录](CHANGELOG.md) · [路线图](ROADMAP.md) · [Apache-2.0](LICENSE)

Yun-ERP 是一款面向 **Ozon 跨境卖家** 的开源 ERP，在本机运行，通过浏览器使用。你可以采集商品，按人民币成本测算卢布售价，批量编辑 SKU，再按店铺上架、跟进审核、调整库存和查看销售统计。

**无需店铺密钥即可试用。** 选择 [Windows 便携包](#windows-便携包)、[源码](#从源码运行)或 [Linux Docker Compose](#linux-本机运行-docker-compose) 启动只读演示。已有数据的用户请先看[升级与回退](docs/upgrade.md)。

![工作台展示开店引导、近七日利润、待处理订单和补货提醒](docs/screenshots/dashboard.webp)

[快速开始](#快速开始) · [首次上架](#首次上架) · [AI 工具](#ai-工具) · [采集扩展](#加载采集扩展可选) · [账号与权限](#账号与权限) · [常见问题](#常见问题) · [开发与测试](#开发与测试)

## 快速开始

| 选择环境 | 启动后打开 | 可以做什么 |
| --- | --- | --- |
| 只读演示 | [127.0.0.1:5001](http://127.0.0.1:5001/#/home) | 浏览 5 个虚构商品和 1 条模拟审核失败记录。禁用配对、发布和定时任务 |
| 正式工作台 | [127.0.0.1:5000](http://127.0.0.1:5000/#/home) | 新建草稿、管理账号。授权店铺后可同步数据、上架和调价 |

两个环境分别保存账号和数据。首次打开时为本机 `admin` 设置至少 8 个字符的独立密码，请勿复用店铺密码。服务重启后需重新登录。

**0.2.1 新增开店引导和商品速览。** 跟随工作台提示连接店铺、同步资料并准备首次上架。点击顶栏任务图标可查看最近任务的进度。在采集箱点击「速览」核对商品，再进入完整编辑。SKU 表格按参考汇率估算毛利，尚未扣除佣金和物流费。

**切换界面语言。** 在登录页或工作台右上角点击地球图标，可随时切换简体中文、English 和 Русский。默认使用简体中文，当前浏览器会按站点记住选择。切换时会保留打开的页签和未保存的草稿。商品内容、店铺名称、AI 文案目标语言保持原样，平台反馈和部分服务端消息可能仍显示原文。

> 仅在可信的本机使用。不要向公网或局域网开放工作台、上传目录或 API。连接真实店铺前请阅读[安全说明](SECURITY.md)。

### Windows 便携包

1. 下载 [Windows x64 ZIP](https://github.com/Jason-24/yun-erp-community/releases/download/v0.2.1/YunERP-0.2.1-Windows-x64.zip) 和 [SHA-256 校验文件](https://github.com/Jason-24/yun-erp-community/releases/download/v0.2.1/YunERP-0.2.1-Windows-x64.zip.sha256)，放在同一目录，按[校验指南](docs/upgrade.md#校验-windows-便携包)核对。
2. 完整解压到新目录，保留 `_internal`。包内已含采集扩展，无需另装 Python 或 Node.js。
3. 双击 `Start-Demo.cmd` 体验演示，或双击 `Start-ERP.cmd` 打开正式工作台。使用期间保留终端窗口，按 `Ctrl+C` 停止。

### 从源码运行

准备 Python 3.10+、Node.js 20+ 和 npm。首次安装需要联网。使用 Git 获取源码，已有源码时只需在项目根目录运行最后一行。

```sh
git clone https://github.com/Jason-24/yun-erp-community.git
cd yun-erp-community
python scripts/setup.py --demo
```

脚本创建或复用 `.venv`，安装依赖并构建前端。Windows 可用 `py -3` 代替 `python`，macOS 和 Linux 可用 `python3`。按 `Ctrl+C` 停止服务。

| 后续操作 | 在项目根目录执行 |
| --- | --- |
| 首次安装并直接启动正式工作台 | `python scripts/setup.py` |
| 已安装，启动正式工作台 | `python scripts/setup.py --start` |
| 再次启动演示 | `python scripts/setup.py --start --demo` |
| 只安装依赖并构建前端 | `python scripts/setup.py --install-only` |

### Linux 本机运行 Docker Compose

在项目根目录使用支持主机网络的 Linux Docker Engine。按需执行其中一条启动命令，服务仅监听本机回环地址。

```sh
# 启动只读演示
docker compose --profile demo up --build -d demo

# 启动正式工作台
docker compose up --build -d erp
```

执行 `docker compose --profile demo down` 可停止两个服务并保留数据。**不要添加 `--volumes`**，它会删除数据卷。

### 体验演示

打开[演示工作台](http://127.0.0.1:5001/#/home)，点击「仅看异常」，打开任务查看模拟审核反馈。再进入[采集箱](http://127.0.0.1:5001/#/collect)，按 `Ctrl+K` 搜索 `DEMO-004`，按回车定位商品。点击「重置」可回到全部 5 个商品。

## 首次上架

以下步骤在**正式工作台**操作。只想练习编辑时，保存草稿即可。

1. **连接店铺**。管理员在「店铺管理 → 添加店铺」填写别名、Client-Id 和 Api-Key，保存后点击「验权」。在顶部选中目标店铺，再到「仓库管理」点击「从 Ozon 同步仓库」。
2. **准备类目和图片**。在「类目资料」同步类目树，到「定时任务」查看进度。在「图片存储」配置 Ozon 可访问的独立对象存储。
3. **整理商品**。在「采集箱」点击「新建商品」，或编辑[扩展采集](#加载采集扩展可选)的草稿。按顶部提示补齐类目、属性、图片、SKU 售价、库存、重量（g）和包装尺寸（mm）。按 `Ctrl+S` 或 `⌘S` 暂存。
4. **提交并复核**。选择「保存并上架」，核对目标店铺、币种与拆分方式。在确认窗口提交后，系统会向 Ozon 发送真实请求。任务受理后，仍需在「上架记录」确认审核结果，并核对各仓库存。

<details>
<summary>查看 SKU 预估毛利与上架前缺项提示</summary>

![编辑器提示未选类目和一个 SKU 缺少重量，表格列出各 SKU 的预估毛利和毛利率](docs/screenshots/product-editor.webp)

</details>

## AI 工具

1. 管理员在「系统设置 → [AI 模型配置](http://127.0.0.1:5000/#/model-manage)」填写服务地址、文案模型和密钥，测试连接后保存。可用示例文本预览提示词，无需调用模型。用户提示词需保留 `{text}`。
2. 在「[AI 文案](http://127.0.0.1:5000/#/ai-write)」选择标题、描述、关键词、翻译或自定义指令，单独指定输出语言。在商品编辑器中可先核对建议再应用到草稿。保存和上架仍需手动操作。
3. 在「[AI 图片](http://127.0.0.1:5000/#/ai-image)」填写图片模型、描述、画幅和数量。文字生成图片使用 `/images/generations`，提供参考图时使用 `/images/edits`。生成成功的图片会存入图片库。连接测试仅验证文案接口 `/chat/completions`。

**升级后请检查已保存的提示词。** 这些模板现在会用于生成。可暂时停用自定义模板，或单独重置当前类型。采集时缺少货源类目的商品会保留待匹配状态，可在编辑页选择类目，或点击「AI 智能匹配」补充货源类目后确认建议。

生成时会向当前服务商发送输入内容和所选参考图，可能产生费用。请勿输入密钥或个人信息，上架前请核对商品参数和单位。

## 加载采集扩展（可选）

1. 在 `chrome://extensions/` 或 `edge://extensions/` 打开开发者模式，选择「加载已解压的扩展程序」。选择源码或便携包中的 `extension/` 目录。也可下载[独立扩展 ZIP](https://github.com/Jason-24/yun-erp-community/releases/download/v0.2.1/YunERP-Extension-0.2.1.zip) 和[校验文件](https://github.com/Jason-24/yun-erp-community/releases/download/v0.2.1/YunERP-Extension-0.2.1.zip.sha256)，核对后解压，选择包含 `manifest.json` 的目录。
2. 正式工作台的管理员在顶栏点击「扩展配对 → 生成新配对码」。在扩展选项中填写本机地址（默认 `http://localhost:5000`）和配对码，点击「测试连接」和「保存设置」。
3. 刷新有权采集的商品页，在侧栏采集或测算价格。支持的站点和访问权限见 [manifest.json](extension/manifest.json)。

配对码允许提交上架，请勿分享。配对码最长有效 24 小时，重新生成、退出账号或重启服务都会使旧码失效。浏览器重启后也需重新配对。「撤销配对」可单独断开扩展并保留工作台登录。

## 账号与权限

管理员在「系统设置 → [账号与权限](http://127.0.0.1:5000/#/accounts)」为每位使用者创建本机账号。**角色决定可以做什么，店铺范围决定可以操作哪些数据。** 新账号默认只读，未指定店铺时看不到店铺业务数据。

| 角色 | 权限 |
| --- | --- |
| 只读 | 查看商品、上架记录、仓库和销售统计 |
| 运营 | 另可编辑、删除和上架商品，同步数据、调价和修改库存 |
| 管理员 | 管理全部店铺、账号、角色、授权、扩展配对和系统配置，查看操作日志 |
| 自定义角色 | 从 20 项业务权限中组合所需操作，例如只允许查看在线商品和修改售价 |

如果只想让同事给东店调价，可以在「[角色管理](http://127.0.0.1:5000/#/roles)」新建角色，勾选「修改售价」，系统会自动勾选「查看在线商品」。为账号选择该角色，在「指定店铺」中只选东店。管理员可在「[操作日志](http://127.0.0.1:5000/#/operation-logs)」按账号和结果核对操作。

「全部店铺」包含未来新增店铺和未分配草稿。更改角色或店铺范围、停用账号、修改密码都会撤销该账号的会话和配对码。详见[店铺范围与草稿分配](docs/reference.md#账号与权限)。

## 数据与备份

**从 0.2.0 升级到 0.2.1 无需迁移数据库。** 从更早版本升级时，首次启动会自动添加业务表。升级前请[停服并备份](docs/upgrade.md)。店铺运营计划默认关闭，按需配置广告凭证和邮件通知。详见[运营中心与批量操作指南](docs/operations.md#运营中心与批量操作)。

源码版工作台可查看近七日已核对利润、待处理订单和低库存商品。管理员可按店铺开启[订单自动同步](docs/operations.md#订单自动同步)、配置[调价保护](docs/operations.md#调价保护)。点击顶部铃铛进入[消息中心](docs/operations.md#消息中心)。订单计划默认暂停，启用后默认每 15 分钟运行一次。

另支持[后台任务与恢复、上架检查、批量操作、SKU 成本档案、订单与利润核对、备份恢复](docs/operations.md)。新表由启动程序自动创建，升级前请先备份。

| 安装方式 | 正式数据 | 演示数据 |
| --- | --- | --- |
| Windows 便携包 | `%LOCALAPPDATA%\Yun-ERP\data` | 数据目录下的 `demo` 子目录 |
| 源码 | `backend/data/` | `backend/data/demo/` |
| Docker Compose | `erp-data` 卷 | `demo-data` 卷 |

**首次启动新版正式服务前**，先停服并备份完整数据目录，包括 `.secret_key`。若设置了 `YUN_ERP_DATA_DIR`，请备份该实际目录。外部 `SECRET_KEY`、配置和云端图片需单独保存。便携包不会自动迁移源码版数据。回退时请同时恢复旧程序和对应的数据快照。具体步骤见[升级、校验与回退](docs/upgrade.md)。

## 常见问题

| 遇到的情况 | 处理方法 |
| --- | --- |
| 找不到「新建商品」或收到 403 | 检查是否在 5001 端口的只读演示中。正式环境请核对角色和店铺范围。 |
| 提示 Ozon API 凭证缺失或失效 | 请管理员在「店铺管理」添加或更新密钥，再点「验权」。工作台会保持登录。 |
| 扩展连接失败 | 检查[正式服务](http://127.0.0.1:5000/api/health)是否返回 `yun-erp-api`，核对扩展地址。配对已失效时，生成新码并保存，刷新商品页。 |
| 源码版只显示 API 说明 | 在根目录执行 `npm --prefix frontend-next run build`，确认已生成 `frontend-next/dist/index.html` 后刷新。 |

## 开发与测试

前端使用 Vue 3、TypeScript、Vite、Element Plus 和 Pinia。后端使用 Flask、SQLite 和 APScheduler。按[源码安装步骤](#从源码运行)安装后，激活 `.venv` 并在根目录运行以下检查。请使用虚构数据和隔离的测试环境。

```sh
python -m unittest discover -s backend/tests -p "test_*.py" -v
npm --prefix frontend-next run test:i18n
npm --prefix frontend-next run typecheck
npm --prefix frontend-next run build
```

- **使用参考**　[页面导航](docs/reference.md#页面导航) · [配置](docs/reference.md#配置) · [业务说明](docs/reference.md#业务说明) · [故障排查](docs/reference.md#常见问题) · [专题文档](docs/reference.md#专题文档)
- **开发参考**　[目录结构与热更新](docs/reference.md#开发与测试) · [常用接口](docs/reference.md#常用接口) · [浏览器回归测试](docs/reference.md#验证命令) · [Windows 打包](docs/reference.md#构建-windows-便携包)
- **参与项目**　[贡献指南](CONTRIBUTING.md) · [反馈与建议](CONTRIBUTING.md#反馈与建议) · [私下报告安全问题](SECURITY.md#报告问题)

## 许可证

本项目采用 [Apache License 2.0](LICENSE)，独立于 Ozon。历史贡献和修改说明见 [NOTICE](NOTICE)，依赖许可见[第三方声明](THIRD_PARTY_NOTICES.md)。平台商标和商品素材归各自权利人所有。
