"""Build a portable Windows ZIP with only application files and the built Vue UI."""
# Modified by Yun-ERP maintainers to distribute notices and multilingual documentation.
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

from verify_package import write_checksum
from third_party import write_notices


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'outputs'


def main():
    if sys.platform != 'win32':
        raise SystemExit('Run the Windows build on Windows.')
    if not (ROOT / 'frontend-next/dist/index.html').is_file():
        raise SystemExit('Build frontend-next first.')
    OUTPUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUTPUT) as tmp:
        work = Path(tmp)
        dist = work / 'dist'
        subprocess.run([
            sys.executable, '-m', 'PyInstaller', '--onedir', '--noupx', '--name', 'YunERP',
            '--distpath', str(dist), '--workpath', str(work / 'build'), '--specpath', tmp,
            '--paths', str(ROOT / 'backend'), '--log-level', 'WARN',
            '--add-data', f'{ROOT / "frontend-next/dist"}:frontend-next/dist',
            '--add-data', f'{ROOT / "backend/templates"}:templates',
            '--add-data', f'{ROOT / "backend/schema.sql"}:.',
            '--add-data', f'{ROOT / "backend/VERSION"}:.',
            '--copy-metadata', 'APScheduler', '--collect-data', 'certifi',
            '--hidden-import', 'apscheduler.triggers.cron',
            '--hidden-import', 'apscheduler.triggers.interval',
            '--hidden-import', 'apscheduler.executors.pool',
            '--hidden-import', 'apscheduler.jobstores.memory',
            str(ROOT / 'backend/serve.py'),
        ], check=True, cwd=ROOT, env=dict(os.environ, YUN_ERP_DATA_DIR=str(work / 'build-data')))
        app = dist / 'YunERP'
        for filename in ('LICENSE', 'NOTICE', 'README.md', 'README.en.md', 'README.ru.md', 'SECURITY.md',
                         'CONTRIBUTING.md', 'CHANGELOG.md', 'ROADMAP.md', 'THIRD_PARTY_NOTICES.md',
                         'docs/upgrade.md', 'docs/reference.md', 'docs/screenshots/dashboard.webp',
                         'docs/screenshots/product-editor.webp', 'docs/operations.md',
                         'docs/screenshots/dashboard-ru.webp', 'docs/screenshots/product-editor-ru.webp'):
            target = app / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / filename, target)
        # The extension must be available as a standalone unpacked Chrome/Edge directory.
        extension = app / 'extension'
        extension.mkdir()
        shutil.copy2(ROOT / 'extension/manifest.json', extension)
        shutil.copy2(ROOT / 'extension/THIRD_PARTY_NOTICES.txt', extension)
        write_notices(app)
        for folder in ('assets', 'components', 'core', 'entrypoints', 'features'):
            for file in (ROOT / 'extension' / folder).rglob('*'):
                if file.is_file() and file.suffix in {'.png', '.svg', '.css', '.html', '.js'}:
                    target = extension / file.relative_to(ROOT / 'extension')
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(file, target)
        (app / '快速开始.txt').write_text(
            '请先完整解压，保留 _internal 目录。\n\n'
            '简体中文 · English · Русский — README.md / README.en.md / README.ru.md\n'
            '双击 Start-Demo.cmd 体验只读演示。演示数据保存在独立的 data\\demo 目录。\n'
            '首次进入每个环境时，分别为本机 admin 设置至少 8 位的独立密码。\n'
            '双击 Start-ERP.cmd 管理真实商品，数据保存在 %LOCALAPPDATA%\\Yun-ERP\\data。\n'
            '浏览器未自动打开时，演示版访问 http://127.0.0.1:5001/ ，正式版访问 http://127.0.0.1:5000/ 。\n'
            '请保留终端窗口，退出时在窗口中按 Ctrl+C。不要同时启动两个正式版。\n'
            '升级前请阅读 docs/upgrade.md，停止服务并备份整个数据目录，包括 .secret_key。\n'
            '浏览器扩展可选，使用正式版时按 README.md 中的说明加载 extension 文件夹。\n',
            encoding='utf-8-sig')
        for name, flag in [('Start-Demo', '--demo'), ('Start-ERP', '')]:
            (app / (name + '.cmd')).write_text(
                '@echo off\nchcp 65001 >nul\ncd /d "%~dp0"\n'
                f'"%~dp0YunERP.exe" {flag}\nif errorlevel 1 pause\n',
                encoding='ascii', newline='\r\n')
        archive = Path(shutil.make_archive(str(OUTPUT / 'YunERP-Windows-x64'), 'zip', dist, 'YunERP'))
        print(archive)
        print(write_checksum(archive))


if __name__ == '__main__':
    main()
