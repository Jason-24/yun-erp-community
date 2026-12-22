# 参与 Yun-ERP

## 反馈与建议

先搜索[已有 Issue](https://github.com/Jason-24/yun-erp-community/issues)。若没有相同问题，可提交[故障反馈](https://github.com/Jason-24/yun-erp-community/issues/new?template=bug_report.yml)或[功能建议](https://github.com/Jason-24/yun-erp-community/issues/new?template=feature_request.yml)。请用虚构商品说明操作和预期结果。使用源码时可运行 `git rev-parse --short HEAD` 获取提交号，使用便携包时可提供 Actions 构建编号。

发现越权或凭证泄露时，请按[安全说明](SECURITY.md)私下报告。请勿将登录信息、扩展配对码、数据库或真实店铺截图附在 Issue 或 PR 中。

## 本地开发

1. 从当前 main 创建独立分支。先检查 git remote -v，避免将旧仓库备份的历史推入当前仓库。
2. 使用 Python 3.10+、Node.js 20+ 和 npm。在根目录运行 `python scripts/setup.py --install-only`。脚本创建或复用 .venv 并按锁文件安装前端依赖。
3. 运行 `python scripts/setup.py --start --demo` 浏览演示数据。需要测试写操作时使用独立副本和临时数据库，模拟平台响应。请勿连接真实店铺。
4. 修改前端时另开终端运行 `npm --prefix frontend-next run dev`，它代理正式本地服务的 5000 端口。Windows PowerShell 可改用 npm.cmd。

## 扩展界面语言

前端在 [语言注册表](frontend-next/src/i18n/index.ts) 中统一配置语言。简体中文原文是翻译键，也是缺少译文时的显示内容。默认选择为 `zh-CN`。

1. 复制 [en.json](frontend-next/src/i18n/en.json) 为同目录下的 `<语言代码>.json`，使用 BCP 47 语言代码。保留键名并翻译值，保留每条文案中的 `{count}` 等占位符，可按目标语言语序调整位置。
2. 在注册表中导入新词典和对应的 Element Plus 语言包。在 `languages` 中添加一项，填入语言自称 `name`、组件语言包 `element` 和词典 `messages`。登录页和工作台共用这份列表。
3. 运行 `npm --prefix frontend-next run test:i18n` 检查词典、常量文案和占位符，构建后验证登录页、页签、搜索与分页。浏览器使用当前站点的 `yunerp_next_locale` 保存语言偏好。

新文案使用 `import { t } from '@/i18n'`，在模板、计算属性或触发消息时调用 `t('共 {total} 件商品', { total })`。新增或修改中文键时同步更新各语言词典。固定选项和路由在显示时翻译，筛选值、权限标识、接口参数和用户录入内容保持不变。

## 验证改动

激活虚拟环境后在根目录执行。Windows 可使用 `.venv\\Scripts\\python.exe`，macOS 和 Linux 可使用 `.venv/bin/python`。

```sh
python -m unittest discover -s backend/tests -p "test_*.py" -v
npm --prefix frontend-next run typecheck
npm --prefix frontend-next run build
git diff --check
```

涉及界面时按 README 运行浏览器回归。涉及扩展时在临时浏览器配置加载 extension，检查配对、取消授权及采集。涉及商品发布、调价或库存时，至少覆盖正常响应、取消、失败和重复请求，禁止使用真实上架任务验证。

## 提交与评审

发起 PR 时按[提交模板](.github/pull_request_template.md)填写改动动机、验证结果和回退方法。

影响安装、升级、配置或日常操作时，请在[变更记录](CHANGELOG.md)的「未发布」下说明用户能观察到的变化和需要采取的操作。完成[路线图](ROADMAP.md)中的任务时，请附上可复现的验证方法。发布时按实际标签和日期归档相应条目。

- 提交应聚焦一个问题，说明用户可观察到的变化。PR 写清复现方法、修改范围、验证结果及未覆盖部分。有数据库变更时附备份和回退步骤。
- 不提交 .env、密钥、数据库、上传目录、运行日志或含身份信息的截图。请用虚构数据演示。敏感问题走 [安全报告](SECURITY.md)。
- 只提交你有权分发的源码和素材。保留原版权声明、许可证和适用的 NOTICE，修改已有文件时注明所做变更。第三方资源需说明来源、版本、许可证及允许分发的依据。未经许可不要提交整页快照、平台静态资源或商业插件代码。
- 暂存后运行 `python scripts/check_release.py --index`。它检查 Git 实际存储的文件，可发现工作目录能运行而提交中含二进制源码的问题。不得把受保护格式的文件作为源码发布，请向权利人取得可分发版本。

## 维护者发布前检查

在干净副本中验证安装、登录、演示、采集和退出。运行 `python scripts/check_release.py --history` 检查本地所有引用，另外核对 GitHub 上的分支、标签、发布附件、Actions 日志和截图。脚本只识别部分常见问题，不能替代人工审核和完整的密钥扫描。

若历史包含不可分发的素材或秘密，请保持仓库私有。先撤销泄露凭证并确认可分发范围，再决定如何发布干净快照。不要直接公开保留问题历史的仓库。
