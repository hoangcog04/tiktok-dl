#!/usr/bin/env python3

import os
import sys
from pathlib import Path

project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))
os.chdir(project_root)

# Windows thường dùng cp1252, gây lỗi khi in tiếng Việt.
if os.name == "nt":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

if __name__ == "__main__":
    from cli.main import main

    main()
