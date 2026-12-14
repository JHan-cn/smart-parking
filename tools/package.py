"""打包可分发的项目压缩包（标准 zip：正斜杠路径 + UTF-8 文件名）。

用法：
    backend\\.venv\\Scripts\\python.exe tools\\package.py
    python tools\\package.py -o D:\\out\\parking.zip

排除：.venv / node_modules / __pycache__ / .git / .workbuddy / 日志 / .env / 抓拍历史 / 本地数据库
保留：frontend/dist（已构建界面，别人不用装 Node）、backend/models（车牌模型，离线可用）
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SKIP_DIRS = {
    ".venv", "venv", "node_modules", "__pycache__", ".git", ".workbuddy",
    ".pytest_cache", ".mypy_cache", "out", ".idea", ".vscode", "shots",
}
SKIP_DIR_PATHS = {(ROOT / "backend" / "storage" / "snapshots").resolve()}
SKIP_FILE_PATTERNS = [
    r"\.log$", r"^\.env$", r"\.pyc$", r"\.db$", r"\.db-journal$",
    r"^\.DS_Store$", r"^Thumbs\.db$", r"\.tmp$",
]

README_TEXT = """智慧停车演示系统 - 快速运行说明
================================

1. 解压到一个「纯英文、无空格」的目录，例如 D:\\smart-parking
2. 双击 start.bat
3. 等控制台出现「服务启动中」，浏览器会自动打开 http://localhost:8000
   （首次运行要装依赖，大约 2-5 分钟，请勿关闭那个黑窗口）
4. 登录账号：admin    密码：Admin@12345

说明：
- 不需要安装 MySQL，程序会自动使用内置 SQLite 数据库
- 不需要安装 Node.js，界面已经构建好，直接走 8000 端口
- 只需要 Python 3.13：脚本会自动检测，找不到会自动下载安装
- 如果 Python 装在自定义目录，可设置环境变量 SMART_PARKING_PY 指向 python.exe
- 想看看图表有数据的样子：先关掉服务窗口，再双击 demo-data.bat 生成近 7 天演示数据，
  然后重新 start.bat 即可（数据是每台电脑各自的，不会同步给别人）
- 想看详细功能与技术说明，请打开 README.md
"""


def _skipped_file(name: str) -> bool:
    return any(re.search(p, name, re.IGNORECASE) for p in SKIP_FILE_PATTERNS)


def collect() -> list[Path]:
    """遍历项目，返回需要打包的文件列表（按相对路径排序）。"""
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        current = Path(dirpath).resolve()
        dirnames[:] = [
            d for d in sorted(dirnames)
            if d not in SKIP_DIRS and (current / d).resolve() not in SKIP_DIR_PATHS
        ]
        for name in sorted(filenames):
            if _skipped_file(name):
                continue
            files.append((current / name).relative_to(ROOT))
    return files


def build(output: Path) -> tuple[int, float, float]:
    files = collect()
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        output.unlink()

    raw_bytes = 0
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for rel in files:
            src = ROOT / rel
            arcname = rel.as_posix()
            zf.write(src, arcname)
            raw_bytes += src.stat().st_size
        # 空目录占位（运行时快照目录被排除，保留目录本身）
        zf.writestr("backend/storage/.gitkeep", "")
        # 首次运行提示，放在包根目录
        zf.writestr("使用说明.txt", README_TEXT)

    return len(files) + 2, raw_bytes / 1048576, output.stat().st_size / 1048576


def main() -> int:
    parser = argparse.ArgumentParser(description="打包智慧停车分发 zip")
    parser.add_argument("-o", "--output", default="", help="输出 zip 路径，默认 out/smart-parking-demo-<时间>.zip")
    args = parser.parse_args()

    default_name = "smart-parking-demo-%s.zip" % time.strftime("%Y%m%d-%H%M")
    output = Path(args.output).resolve() if args.output else (ROOT / "out" / default_name)

    print(f"[1/2] 收集文件并压缩 ... 输出 {output}")
    count, raw_mb, zip_mb = build(output)

    print("[2/2] 完成")
    print(f"      文件数 {count}，解压后约 {raw_mb:.1f} MB，压缩包 {zip_mb:.1f} MB")
    print(f"      路径：{output}")
    print("")
    print("发给别人后，对方解压 -> 双击 start.bat 即可。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
