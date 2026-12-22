# 升级、校验与回退

适用于 Yun-ERP 本机社区版。先在只读演示中检查新版本，安排一段暂停采集、发布、调价和库存操作的时间。正式服务启动时会迁移数据库，并可能恢复后台任务。**在第一次启动新版正式服务之前完成备份。**

## 升级到 0.2.1

从 0.2.0 升级无需迁移数据库。先保存打开的草稿，按下方步骤停服、备份并安装新版本。启动后刷新浏览器，检查顶栏任务预览和采集箱商品详情。

从 0.1.2 或更早版本升级时，先保存打开的商品草稿，停服后备份完整数据目录和密钥。首次启动新版会在原 SQLite 数据库自动新增草稿请求、履约与退货、流水匹配、采购、货号规则、广告和店铺计划等业务表，并更新库存提醒触发器，无需手工执行 SQL。回退时请同时恢复原程序和数据库快照。

使用管理员账号确认订单、库存和成本档案后，再按[运营指南](operations.md#运营中心与批量操作)逐店配置同步和邮件提醒。新增的「店铺运营计划」默认关闭。原有订单同步和备份计划保留原设置。

从 0.0.2 便携版升级时会一并启用 0.1.0 引入的数据库迁移，详见[运营指南](operations.md)。从 0.1.0 升级时无需手动调整数据库。新版本会使用之前保存的 AI 提示词，首次生成前请在「AI 模型配置」点击「本地预览」检查模板。预览不会调用模型。

启动后打开[健康检查](http://127.0.0.1:5000/api/health)，确认 `data.version` 为 `0.2.1`。演示模式使用 5001 端口。扩展仍使用独立的版本号。

从 0.0.1 升级时，程序会在事务中重建账号表以支持只读角色，保留账号 ID、密码和店铺关联。原管理员继续使用原密码。新增自定义角色、店铺范围和操作日志表或字段。已存在的账号保留全部店铺范围，管理员应在启用账号前核对授权。旧版中无法登录的运营账号会被设为停用，核实身份和角色后可在「系统设置 → 账号与权限」重置密码并启用。如需回退，请一并恢复升级前的程序和数据快照，升级后新建的账号和业务记录不会出现在旧快照中。

## 校验 Windows 便携包

从以下两个来源中选一个，确保 ZIP 和同名的 `.zip.sha256` 来自同一次发布或构建。将两个文件放在同一个目录。

- [Releases](https://github.com/Jason-24/yun-erp-community/releases) 提供带版本号的 ZIP 和校验文件。记下发布说明中对应的 SHA-256。独立扩展包可用同样步骤校验。
- [Actions](https://github.com/Jason-24/yun-erp-community/actions/workflows/ci.yml) 中选择本仓库 `main` 上目标提交的成功构建，记下 Windows 任务摘要里的 SHA-256。下载 `YunERP-Windows-x64-bundle` 并解压外层附件，取出 `YunERP-Windows-x64.zip` 和校验文件。

在下载目录打开 PowerShell，把第一行的文件名改成实际下载的 ZIP 文件名后运行。

```powershell
$zip = 'YunERP-0.2.1-Windows-x64.zip'
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $zip -ErrorAction Stop).Hash.ToLowerInvariant()
$record = (Get-Content -LiteralPath "$zip.sha256" -Raw -ErrorAction Stop).TrimEnd()
if ($record -cne "$hash  $zip") { throw '校验失败，请停止安装并重新下载' }
Write-Output $hash
```

把输出的 64 位值与发布说明或构建摘要逐位核对。只有一致时才将 ZIP 解压到新目录。若附件、摘要缺失或值不一致，先停止安装，重新核对仓库和提交来源。校验文件可发现下载损坏，单独取得的 ZIP 和校验文件无法证明发布者身份。

用源码自行打包时，可从项目根目录运行 `python scripts/verify_package.py outputs/YunERP-Windows-x64.zip`。它还会检查 ZIP 内的关键文件、目录结构和常见运行数据，无需启动程序。旧版没有校验文件时，请保留原来的程序目录用于回退。

## 升级前的快照

1. 记下当前版本、启动方式和数据位置。源码版可用 `git rev-parse HEAD` 查看提交号。记录商品数量、最近一次上架状态及未完成任务，便于恢复后核对。
2. 等待正在运行的任务结束，暂停定时计划。用 Ctrl+C 停止源码版或便携包的正式和演示服务，确认没有其他进程在写入同一数据库。Compose 的停服命令见下文。
3. 将旧程序、配置和完整数据副本放在仓库及同步目录之外的私有位置。使用新的备份目录，保留上一份可恢复的副本。备份后核对文件清单、大小及可读性。

| 运行方式 | 默认正式数据位置 | 还要保留 |
| --- | --- | --- |
| 源码 | `backend/data/` | 原提交、依赖文件、`backend/.env`（若有）及进程环境配置 |
| Windows 便携包 | `%LOCALAPPDATA%\Yun-ERP\data` | 旧程序完整目录，包括 `_internal` 和扩展 |
| Linux Compose | `erp-data` 卷在容器内挂载到 `/var/lib/yun-erp` | 旧镜像、Compose 文件、项目名及自定义配置。演示使用独立的 `demo-data` 卷 |

若设置了 `YUN_ERP_DATA_DIR`，以启动进程实际使用的目录为准。演示库在对应数据根目录下的 `demo/` 中。正式数据副本应包含 `yunerp.db`、仍存在的 `-wal` 和 `-shm` 附属文件、`uploads/`、`gallery/` 及隐藏的 `.secret_key`。如果使用外部 `SECRET_KEY`，另行妥善保存原值。对象存储中的图片需单独备份。不要把快照、配置或配对码提交到 Git。

## 源码和便携包

- **源码**。在新目录准备目标提交，执行 `python scripts/setup.py --install-only`，再用 `python scripts/setup.py --start --demo` 检查演示。保留新版本 `backend/data/` 中随源码分发的 Python 模块。使用旧数据的工作副本时，先在终端设置 `YUN_ERP_DATA_DIR` 为副本的绝对路径，恢复原来的配置和密钥，再运行 `python scripts/setup.py --start`。此变量在读取 `.env` 前生效，后续启动也要保留。
- **便携包**。在已校验的新目录双击 `Start-Demo.cmd`，检查演示后停止。确认快照已完成，再用 `Start-ERP.cmd` 启动。新旧程序默认使用同一个正式数据目录，不要同时运行。
- **回退**。停止新服务，单独保留升级后的数据用于核对。在空目录中复制升级前的完整快照，恢复当时的配置和密钥。让旧程序指向此副本，或先将当前数据目录改名留存，再把副本放回原路径。使用旧源码和匹配的依赖，或使用保留的旧便携包启动。不要让旧程序直接打开已迁移的数据库。

## Linux Compose

在原项目目录执行。以下示例适用于仓库默认的 `compose.yaml`，使用 [Compose 一次性容器](https://docs.docker.com/reference/cli/docker/compose/run/)读写数据卷。先停服，再将正式卷导出到私有目录。若部署时指定了 `-p`，所有原项目命令应沿用相同项目名。

```sh
set -eu
umask 077
backup=$(mktemp -d "$HOME/yun-erp-backup.XXXXXXXX")
echo "$backup"
docker compose --profile demo stop
cp compose.yaml "$backup/compose.yaml"
docker image save -o "$backup/image.tar" yun-erp:local
docker compose run --rm --no-deps -T --entrypoint tar erp -C /var/lib/yun-erp -cf - . > "$backup/data.tar"
tar -tf "$backup/data.tar" | grep -Fx './yunerp.db'
```

如需保留演示账号，另用 `docker compose --profile demo run --rm --no-deps -T --entrypoint tar demo -C /var/lib/yun-erp -cf - . > "$backup/demo.tar"`。先核对备份，再在保持原项目名的情况下更新源码，运行 `docker compose up --build -d erp`。不要执行 `down --volumes`。

需要回退时，停止升级后的项目。以下命令在**新的 Compose 项目和空卷**中恢复正式数据，保留升级后的卷。请在同一个终端继续，或将 `backup` 重新设为刚才记录的绝对路径。载入旧镜像会将本机的 `yun-erp:local` 标签指回旧版本。

```sh
set -eu
docker compose --profile demo stop
cd "$backup"
docker image load -i image.tar
export COMPOSE_PROJECT_NAME="yun-erp-restore-$(date +%s)"
docker compose run --rm --no-deps -T --entrypoint sh erp -ec 'cd /var/lib/yun-erp && test -z "$(ls -A)" && tar -xf -' < data.tar
docker compose up --no-build -d erp
echo "$COMPOSE_PROJECT_NAME"
```

记下新项目名。后续在恢复目录中使用 `docker compose -p <新项目名>` 管理恢复后的服务。旧项目保持停止，防止端口冲突和重复执行任务。

## 恢复后核对

- 在「系统设置 → 账号与权限」核实账号和店铺范围。按需创建自定义角色，在采集箱给历史未分配商品指定店铺。切换到受限账号验证商品、上架记录和销售统计，再由管理员检查操作日志。旧版本无法执行新权限规则，请勿使用旧程序直接打开升级后的数据库。
- 查看[健康检查](http://127.0.0.1:5000/api/health)，用原管理员账号登录。若出现首次初始化页面、原商品消失或密钥解密失败，立即停服并核对数据路径及密钥。
- 检查商品数量、图片、店铺配置、上架记录和最近任务。重新加载对应版本的扩展并配对，确认无误后再恢复定时计划。
- 本地回退会丢失快照之后的本地修改。已提交到平台的上架、价格和库存变更仍然有效。先核对平台结果，避免重复提交。
