<!-- English edition of the Yun-ERP community guide, maintained by the Yun-ERP project. -->
# Yun-ERP Community Edition

[简体中文](README.md) · **English** · [Русский](README.ru.md)　|　[Download 0.2.1](https://github.com/Jason-24/yun-erp-community/releases/tag/v0.2.1) · [Changelog](CHANGELOG.md) · [Roadmap](ROADMAP.md) · [Apache-2.0](LICENSE)

Yun-ERP is an open-source ERP for **Ozon sellers**. It runs on your computer and opens in your browser. Import products from supplier pages, calculate selling prices in RUB from costs in CNY, edit SKUs in bulk, and publish to individual stores. Track moderation, stock, and sales in the same workspace.

**Try the read-only demo without an Ozon API key.** Use the [Windows package](#windows-portable-package), [source code](#run-from-source), or [Docker Compose on Linux](#docker-compose-on-linux). If you already have data, [back it up before upgrading](#data-and-backups).

![Dashboard with a store setup checklist, seven-day profit chart, pending orders and low-stock alerts](docs/screenshots/dashboard.webp)

[Quick start](#quick-start) · [First listing](#publish-your-first-listing) · [AI tools](#ai-tools) · [Extension](#optional-browser-extension) · [Permissions](#accounts-and-permissions) · [Troubleshooting](#troubleshooting) · [Development](#development-and-testing)

**Version 0.2.1 adds a setup checklist and a product preview.** Follow the steps on the dashboard to prepare your first listing. Click the task icon in the top bar to check recent progress. In Collected products, use Quick view to inspect a draft before editing. The SKU table estimates gross margin using a reference exchange rate, before commission and shipping. [Back up your data](#data-and-backups) before upgrading. No database migration is needed from 0.2.0.

**Interface language.** Use the globe on the sign-in page or at the top right of the workspace to switch between 简体中文, English and Русский. The browser remembers the choice for each site. Simplified Chinese is the default. Switching keeps your tabs and unsaved drafts open. Product content, store names and the AI output language stay unchanged. Some server and platform messages remain in their original language.

## Quick start

| Mode | Open after startup | What you can do |
| --- | --- | --- |
| Read-only demo | [127.0.0.1:5001](http://127.0.0.1:5001/#/home) | Explore five sample products and one simulated rejection. Extension pairing, publishing, and scheduled jobs are disabled. |
| Live workspace | [127.0.0.1:5000](http://127.0.0.1:5000/#/home) | Create drafts and manage accounts. Connect a store to sync data, publish products, and change prices. |

Each mode has its own accounts and database. On first use, set a separate password of at least eight characters for the local `admin` account. Keep it different from your store password. Sign in again after restarting the service.

> Run Yun-ERP on a trusted computer. Keep the workspace, uploads, and API accessible only from that computer. Read the [security guide](SECURITY.md) before connecting a live store.

### Windows portable package

1. Download the [Windows x64 ZIP](https://github.com/Jason-24/yun-erp-community/releases/download/v0.2.1/YunERP-0.2.1-Windows-x64.zip) and its [SHA-256 file](https://github.com/Jason-24/yun-erp-community/releases/download/v0.2.1/YunERP-0.2.1-Windows-x64.zip.sha256) into the same folder. In PowerShell, run `Get-FileHash .\YunERP-0.2.1-Windows-x64.zip -Algorithm SHA256`. Check the hash against both the checksum file and the [release notes](https://github.com/Jason-24/yun-erp-community/releases/tag/v0.2.1).
2. If the hashes match, extract the entire ZIP into a new folder. Keep `_internal` in place. The package includes the browser extension and runs without a separate Python or Node.js installation.
3. Double-click `Start-Demo.cmd` for the demo or `Start-ERP.cmd` for the live workspace. Keep the terminal open. Press `Ctrl+C` there to stop the service.

### Run from source

Install Python 3.10+, Node.js 20+, and npm. The first installation needs internet access. Clone the repository with Git or, if you already have the source, run just the last line in the repository root.

```sh
git clone https://github.com/Jason-24/yun-erp-community.git
cd yun-erp-community
python scripts/setup.py --demo
```

The script creates or reuses `.venv`, installs dependencies, and builds the frontend. If `python` is unavailable, use `py -3` on Windows or `python3` on macOS and Linux. Press `Ctrl+C` to stop the service.

| Task | Command from the repository root |
| --- | --- |
| Install and start the live workspace directly | `python scripts/setup.py` |
| Start the live workspace after installation | `python scripts/setup.py --start` |
| Restart the demo | `python scripts/setup.py --start --demo` |
| Install dependencies and build only | `python scripts/setup.py --install-only` |

### Docker Compose on Linux

Use Docker Engine on Linux with host networking. Run the command for your preferred mode from the repository root. Both services listen on the loopback interface.

```sh
# Start the read-only demo
docker compose --profile demo up --build -d demo

# Start the live workspace
docker compose up --build -d erp
```

Run `docker compose --profile demo down` to stop both services and keep their data. **Do not add `--volumes`.** It deletes the named volumes.

### Explore the demo

Open the [demo dashboard](http://127.0.0.1:5001/#/home), select **仅看异常** (errors only), and open the task to see the simulated rejection. In the [product inbox](http://127.0.0.1:5001/#/collect) (采集箱), press `Ctrl+K`, search for `DEMO-004`, and press Enter. Select **重置** (reset) to see all five products again.

## Publish your first listing

Use the **live workspace** for these steps. If you only want to practice editing, stop after saving a draft.

1. **Connect your store.** As an administrator, open **店铺管理 → 添加店铺** (add store). Enter an alias, Client-Id, and Api-Key. Save and click **验权** to verify access. Select the store in the top bar, then choose **仓库管理 → 从 Ozon 同步仓库** to sync warehouses.
2. **Prepare categories and images.** Sync the category tree in **类目资料** and check progress in **定时任务**. Under **图片存储**, configure separate object storage with image URLs that Ozon can fetch.
3. **Edit a product.** In **采集箱**, click **新建商品** (new product) or open a draft from the [extension](#optional-browser-extension). Check the category, required attributes, images, SKU prices, stock, weight in grams, and package dimensions in millimetres. Save with `Ctrl+S` or `⌘S`.
4. **Submit and verify.** Choose **保存并上架** (save and publish). Review the store, currency, and SKU grouping. Confirming submission sends a live request to Ozon. Once Ozon accepts the task, check moderation in **上架记录** (listing history) and verify stock in each warehouse.

<details>
<summary>See estimated SKU margins and missing listing details</summary>

![The editor shows estimated gross margins and flags a missing category and one missing SKU weight](docs/screenshots/product-editor.webp)

</details>

## AI tools

1. In **System settings → [AI models](http://127.0.0.1:5000/#/model-manage)**, an administrator can enter the service URL, text model and API key, test the connection and save. Preview a prompt with sample text locally. Keep `{text}` in the user template.
2. In **[AI writing](http://127.0.0.1:5000/#/ai-write)**, choose a title, description, keywords, translation or custom instruction. Set the output language independently. The product editor lets you review and edit suggestions before applying them to a draft.
3. In **[AI images](http://127.0.0.1:5000/#/ai-image)**, set the image model, prompt, size and number of images. The active provider must support `/images/generations` for text prompts or `/images/edits` for a reference image. Results are saved to the image library. The connection test checks only `/chat/completions`.

**Review saved prompts after upgrading.** They now take effect during generation. You can disable a custom template or reset just the selected type. If the source category is missing, pick one in the editor or enter the supplier’s category when prompted and review the AI suggestion.

Generation sends your input and any selected reference image to the configured provider and may incur charges. Keep credentials and personal information out of prompts. Check facts and units before listing.

## Optional browser extension

1. Open `chrome://extensions/` or `edge://extensions/`, enable developer mode, and choose **Load unpacked**. Select `extension/` in the source tree or Windows package. Alternatively, download the [extension ZIP](https://github.com/Jason-24/yun-erp-community/releases/download/v0.2.1/YunERP-Extension-0.2.1.zip) and [checksum](https://github.com/Jason-24/yun-erp-community/releases/download/v0.2.1/YunERP-Extension-0.2.1.zip.sha256), verify the archive, extract it, and select the folder containing `manifest.json`.
2. As an administrator in the live workspace, click **扩展配对 → 生成新配对码** in the top bar. Copy the pairing code. In the extension options, enter the local URL (default `http://localhost:5000`) and the code. Click **测试连接** (test connection), then **保存设置** (save settings).
3. Reload a product page you have permission to use. Open the sidebar to import the product or calculate a price. See [manifest.json](extension/manifest.json) for supported sites and permissions.

Keep the code private. It allows the extension to submit listings. Codes expire after 24 hours at most. Generating a new code, signing out, or restarting the service invalidates the old code. Pair again after restarting your browser. **撤销配对** disconnects the extension while keeping you signed in.

## Accounts and permissions

Administrators can create local accounts under **系统设置 → [账号与权限](http://127.0.0.1:5000/#/accounts)**. The role controls actions. Store assignments control which data the account can access. New accounts default to read-only access with no stores assigned.

| Role | Access |
| --- | --- |
| Viewer (只读) | View products, listing history, warehouses, and sales reports. |
| Operator (运营) | Also edit, delete, and publish products, sync data, and change prices and stock. |
| Administrator (管理员) | Manage all stores, accounts, roles, credentials, pairing, and system settings. Review the audit log. |
| Custom role (自定义角色) | Choose from 20 business permissions on the current branch, including order and finance access. |

The source branch adds a dashboard for reconciled profit, pending orders and low stock. Admins can opt stores into scheduled FBS and FBO order sync (off by default, every 15 minutes when enabled) and set store price floors and maximum percentage cuts. The bell opens a personal inbox with shipment, stock, publishing, sync and job notifications.

Other features include resumable background jobs, publishing checks, bulk price and stock changes, SKU costs, shipment reconciliation and local backups. See the [operations guide in Chinese](docs/operations.md). Back up your data before upgrading.

To let someone change prices only for Store A, create a role in [角色管理](http://127.0.0.1:5000/#/roles) and select **修改售价**. The app adds the required **查看在线商品** permission. Assign the role and select only Store A under **指定店铺**. Filter the [audit log](http://127.0.0.1:5000/#/operation-logs) (操作日志) by account and outcome to review changes.

**全部店铺** (all stores) includes future stores and unassigned drafts. Changing an account’s role, store access, or password revokes its sessions and pairing codes. Disabling the account does the same. See [store access and draft assignment](docs/reference.md#账号与权限).

## Data and backups

| Installation | Live data | Demo data |
| --- | --- | --- |
| Windows portable package | `%LOCALAPPDATA%\Yun-ERP\data` | The `demo` subfolder |
| Source | `backend/data/` | `backend/data/demo/` |
| Docker Compose | `erp-data` volume | `demo-data` volume |

**Before starting a new version in live mode**, stop the service and back up the entire data directory, including `.secret_key`. If you set `YUN_ERP_DATA_DIR`, use that directory. Save any external `SECRET_KEY`, configuration, and cloud images separately. The Windows package does not automatically migrate data from a source installation. To roll back, restore the old program with its matching snapshot. See the [upgrade and recovery guide](docs/upgrade.md).

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| The new product button is missing or a request returns 403 | Check whether you opened the read-only demo on port 5001. In live mode, check the role and assigned stores. |
| Ozon credentials are missing or invalid | Ask an administrator to update the key in **店铺管理** and click **验权**. Your workspace session stays active. |
| The extension can’t connect | Check that the [live health endpoint](http://127.0.0.1:5000/api/health) returns `yun-erp-api` and confirm the server URL. If pairing expired, save a new code and reload the product page. |
| Only the API page appears when running from source | Run `npm --prefix frontend-next run build` from the repository root. Check for `frontend-next/dist/index.html` and refresh. |

## Development and testing

The frontend uses Vue 3, TypeScript, Vite, Element Plus, and Pinia. The backend uses Flask, SQLite, and APScheduler. After [installing from source](#run-from-source), activate `.venv` and run these checks from the repository root. Use isolated test data and simulated platform responses.

```sh
python -m unittest discover -s backend/tests -p "test_*.py" -v
npm --prefix frontend-next run test:i18n
npm --prefix frontend-next run typecheck
npm --prefix frontend-next run build
```

- **User guides** · [Navigation](docs/reference.md#页面导航) · [Configuration](docs/reference.md#配置) · [Workflows](docs/reference.md#业务说明) · [Troubleshooting](docs/reference.md#常见问题) · [Topic index](docs/reference.md#专题文档)
- **Developer guides** · [Project layout and hot reload](docs/reference.md#开发与测试) · [API reference](docs/reference.md#常用接口) · [Browser tests](docs/reference.md#验证命令) · [Windows builds](docs/reference.md#构建-windows-便携包)
- **Get involved** · [Contributing](CONTRIBUTING.md) · [Bugs and feature requests](CONTRIBUTING.md#反馈与建议) · [Report security issues privately](SECURITY.md#报告问题)

## License

Yun-ERP is an independent project licensed under the [Apache License 2.0](LICENSE). It has no affiliation with Ozon. See [NOTICE](NOTICE) for credits and modifications, and [third-party notices](THIRD_PARTY_NOTICES.md) for dependency licenses. Trademarks and product content belong to their respective owners.
