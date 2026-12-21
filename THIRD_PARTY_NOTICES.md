# 第三方组件与许可

Yun-ERP 社区版采用 [Apache License 2.0](LICENSE)，项目贡献者见 [NOTICE](NOTICE)。第三方组件保留各自的许可和版权声明。重新分发应用或扩展时，请一并保留对应文件。

| 使用位置 | 发布包中的声明 | 来源 |
| --- | --- | --- |
| 浏览器扩展 | 扩展根目录的 `THIRD_PARTY_NOTICES.txt` | 内联 SVG 图标使用了 [Lucide 和 Feather](https://github.com/lucide-icons/lucide/blob/main/LICENSE) 的图形，项目调整了笔画和展示方式。 |
| Web 前端 | `frontend-next/dist/THIRD_PARTY_NOTICES.txt` | 构建脚本按 `package-lock.json` 中的运行时依赖收集已安装版本的许可，涵盖 Vue、Element Plus 等组件。 |
| Windows 便携包 | 应用根目录的 `THIRD_PARTY_NOTICES.txt` | 汇总前端与扩展的声明、Python 解释器许可、Python 运行时依赖及 [PyInstaller](https://pyinstaller.org/en/stable/license.html) 的许可与例外条款。 |

## 构建与核对

- `npm --prefix frontend-next run build` 在构建后运行 `frontend-next/scripts/notices.mjs`。缺少许可文本或版本与锁文件不一致时构建会失败。
- `python scripts/build_windows.py` 通过 `scripts/third_party.py` 从打包环境读取许可。校验脚本 `scripts/verify_package.py` 检查应用、前端和扩展的声明是否在包内。
- 个别安装包没有附带许可文本。仓库按版本保存了 [Vue Devtools API 6.6.4](https://github.com/vuejs/devtools-v6/blob/v6.6.4/LICENSE)、[lodash-unified 1.0.3](https://www.npmjs.com/package/lodash-unified/v/1.0.3) 和 [Flask-CORS 6.0.5](https://github.com/corydolphin/flask-cors) 的许可补充文件。升级这些依赖时请核对上游声明并更新对应文本。

平台商标和用户导入的商品、图片、店铺资料由各自权利人管理。
