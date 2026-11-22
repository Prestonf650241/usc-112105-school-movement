"""命令行入口：在 Python 隔离模式（-I）下也能找到 sportopp 包。

用法：
    python3 -I run_report.py [data目录] [输出目录]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sportopp.report import main  # noqa: E402

if __name__ == "__main__":
    main()
