# 类目佣金

侧栏「内容与工具 → 类目佣金」（`#/commissions`）展示 Ozon 中国跨境店普通 RFBS / FBP 类别表，支持中文、英文、俄文商品类型、类目与品牌搜索，以及类目过滤、分页、履约方案展示切换。

点击「导入 Excel 更新」，选择官方 `.xlsx` 文件。支持 `MP Tree Tarifs CN` 汇总和 `Full ChinaHK` 明细两个工作表，读取各自表头中三档 RFBS、FBP 佣金及 `Starts from DD/MM/YYYY` 生效日期。价格分档保持官方的卢布口径：0–1500、1500.01–5000、5000.01 及以上。品牌特殊费率保留为独立明细，不按类型名称合并。

上传限制为 8 MB；每个目标工作表最多 50000 行、64 列，ZIP 总解压体积不超过 64 MB。验证表头、日期、完整性及佣金范围后，在一个 SQLite 事务内保存完整快照。任意行缺少费率、出现公式或格式错误则整次拒绝，原数据保持可用。文件内公式不会执行。WHD 专用文件及表头不纳入普通佣金。

最新成功导入的快照为默认展示版本；可从「导入历史」切换查看旧版。重复文件按 SHA-256 识别，不重复写入，也不会重新激活旧版。生效日期作为来源元数据展示，用户需按订单时点选择相应版本。明细行支持「用于定价」将商品及品牌规则带到默认 CEL 定价器；定价器自动采用截至中国时区当天已生效的最近导入版本，按方案和售价分档使用佣金。更新表后自动核对并重算新的测算，历史快照保留原值，已上架商品价格不自动改写。完整交互和计算规则见 `calculator-commission.md`。

新表由现有 `db.init_db()` 在后端启动时创建，升级后重启后端、刷新前端即可使用。

接口：`GET /api/commissions/versions`、`GET /api/commissions`（`kind=detail|summary`、`versionId`、`keyword`、`category`、`page`、`pageSize`）、`POST /api/commissions/import`（multipart `file`）。历史版本和明细分别保存于 `commission_versions`、`commission_entries`。

验证：`python -m unittest discover -s backend/tests -p test_commissions.py`；浏览器测试 `node --test frontend/tests/commissions.browser.cjs`（需 Playwright）。测试使用临时数据库；本地存在用户提供的官方文件时，验证其 80 条汇总、10795 条明细和真实上传查询。
