# Yun-ERP 社区版路线图

社区版面向在本机管理 Ozon 店铺的卖家。优先改进安装、试用、升级和日常操作中容易出错的环节。本文用可复现的结果描述目标，具体版本和时间取决于验证进度。

## 当前可用

| 使用场景 | 已实现的功能 | 如何体验或核对 |
| --- | --- | --- |
| 运营中心 | 对比店铺经营和广告表现，查看补货建议、采购到货和退货原因 | 按[运营指南](docs/operations.md#运营中心与批量操作)配置货号规则、同步和邮件提醒 |
| 订单与商品 | FBS 整单打包、打印面单、发运单、批量对账、Excel 导入导出、跨店复制和批量 AI 文案 | [运营回归测试](backend/tests/test_merchant.py)覆盖模拟平台回执、重复提交、利润保护和店铺隔离 |
| 每日运营 | 首页查看已核对利润、待处理包裹和补货清单，按店铺维护 SKU 成本档案 | 按[操作指南](docs/operations.md)从七日利润图进入结算明细，核对 SKU 盈亏 |
| 后台执行 | 批量改价、库存、订单及流水同步支持中断后继续和逐项结果 | [恢复与权限回归](backend/tests/test_seller_workflow.py)模拟进程中断、调价冲突及部分回执 |
| 自动化运营 | 订单定时同步、按店铺设置最低售价和最大降幅、个人消息中心 | [自动化测试](backend/tests/test_automation.py)覆盖断网补拉、价格边界、消息归档和权限隔离 |
| 第一次试用 | 独立的演示账号、5 个虚构商品和 1 条模拟审核失败记录 | 按[快速开始](README.md#快速开始)启动演示，查看采集箱和上架记录 |
| 管理本机工作台 | 内置和自定义角色、店铺级权限、账号管理、操作日志、扩展配对与撤销，演示模式禁止配对和发布 | 阅读[安全说明](SECURITY.md)，查看[访问控制测试](backend/tests/test_release_access.py)和[浏览器测试](frontend-next/tests/permissions_browser.py) |
| 本地部署 | 源码安装、Windows 便携包构建、Linux Compose 配置 | 参阅 [Windows 使用说明](README.md#windows-便携包)与 [Linux 使用说明](README.md#linux-本机运行-docker-compose) |
| 参与维护 | Git 源码检查、自动化回归、故障反馈和功能建议表单 | 按[贡献指南](CONTRIBUTING.md)复现问题并验证修改 |

## 发布维护

- Windows 构建生成 SHA-256 文件，下载者可在运行程序前[核对归档](docs/upgrade.md#校验-windows-便携包)。[回归测试](backend/tests/test_release_package.py)覆盖文件缺失和内容变化。
- 源码、便携包和 Compose 的[升级与回退指南](docs/upgrade.md)列出数据位置、快照步骤和恢复后的核对项。

## 待讨论

以下方向需要先收集实际场景。欢迎通过[功能建议](https://github.com/Jason-24/yun-erp-community/issues/new?template=feature_request.yml)说明操作频率、失败代价和可用虚构数据验证的例子。

- **安装诊断**。遇到端口占用或前端未构建时，能否直接指出失败环节和可执行的恢复步骤？
- **备份保留策略**。已支持[隔离恢复演练](docs/operations.md)，后续收集磁盘容量、保留份数和异地归档需求。
- **扩展升级**。浏览器重启后配对失效时，如何让用户区分需要重新配对、服务未启动和版本不兼容？

已合入的变化见[变更记录](CHANGELOG.md)。报告问题前请搜索[已有 Issue](https://github.com/Jason-24/yun-erp-community/issues)，安全问题请按[私密报告流程](SECURITY.md#报告问题)处理。
