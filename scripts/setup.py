"""Cross-platform installer and launcher. Run with Python 3.10+."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / '.venv'
PYTHON = VENV / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


def run(*args, env=None):
    subprocess.run(args, cwd=ROOT, env=env, check=True)


def check_source():
    for path in sorted((ROOT / 'backend').rglob('*.py')):
        if 'data' in path.relative_to(ROOT).parts and path.parent != ROOT / 'backend/data':
            continue
        try:
            compile(path.read_bytes(), str(path), 'exec')
        except (ValueError, SyntaxError) as exc:
            raise SystemExit(f'无法编译 {path.relative_to(ROOT)}。请获取可读的源码版本。{exc}') from exc


def main():
    parser = argparse.ArgumentParser(description='Yun-ERP 本地安装与启动')
    parser.add_argument('--start', action='store_true', help='直接启动，跳过依赖安装和构建')
    parser.add_argument('--demo', action='store_true', help='启动独立只读演示，使用端口 5001')
    parser.add_argument('--install-only', action='store_true', help='安装并构建后退出')
    options = parser.parse_args()
    if options.install_only and (options.demo or options.start):
        parser.error('--install-only 不能与 --demo 或 --start 同用')
    if sys.version_info < (3, 10):
        parser.error('需要 Python 3.10 或更新版本')
    check_source()
    if not options.start:
        npm = shutil.which('npm.cmd' if os.name == 'nt' else 'npm')
        node = shutil.which('node')
        if not npm or not node or int(subprocess.check_output(
                [node, '-p', 'process.versions.node.split(".")[0]'])) < 20:
            parser.error('需要 Node.js 20+ 和 npm')
        if not PYTHON.exists():
            venv.create(VENV, with_pip=True)
        run(PYTHON, '-m', 'pip', 'install', '-r', 'backend/requirements.txt')
        run(npm, '--prefix', 'frontend-next', 'ci', '--no-audit', '--no-fund')
        run(npm, '--prefix', 'frontend-next', 'run', 'build')
    if options.install_only:
        return
    if not PYTHON.exists() or not (ROOT / 'frontend-next/dist/index.html').is_file():
        parser.error('首次使用请去掉 --start，安装依赖并构建前端')
    env = {**os.environ, 'PYTHONUTF8': '1', 'YUN_ERP_DEMO': '1' if options.demo else '0'}
    if options.demo:
        env['HOST'] = '127.0.0.1'
        print('只读演示 · http://127.0.0.1:5001/ · 数据与正式环境隔离', flush=True)
    run(PYTHON, 'backend/app.py', env=env)


if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode or 1)
    except KeyboardInterrupt:
        sys.exit(130)
