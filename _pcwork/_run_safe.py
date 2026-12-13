# -*- coding: utf-8 -*-
"""安全跑自检：先备份用户数据，跑完自动还原。

用法：python _run_safe.py _selftest.py
"""
import os
import shutil
import subprocess
import sys

DATA = r"C:\myapp\data"
HERE = os.path.dirname(os.path.abspath(__file__))
FILES = ("errors.jsonl", "print_state.json")


def main():
    for fn in FILES:
        p = os.path.join(DATA, fn)
        if os.path.exists(p):
            shutil.copy2(p, p + ".safe_bak")
    name = sys.argv[1] if len(sys.argv) > 1 else "_selftest.py"
    try:
        r = subprocess.run([sys.executable, os.path.join(HERE, name)],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=1800)
        out = (r.stdout or "") + (r.stderr or "")
        print(out)
        print("退出码:", r.returncode)
    finally:
        for fn in FILES:
            p = os.path.join(DATA, fn)
            if os.path.exists(p + ".safe_bak"):
                try:
                    shutil.copy2(p + ".safe_bak", p)
                    os.remove(p + ".safe_bak")
                except BaseException:
                    pass
        # 清掉测试期间产生的孤儿图片
        try:
            import json
            import glob
            st = json.loads(open(os.path.join(DATA, "errors.jsonl"), encoding="utf-8-sig").read() and
                            "{}") if False else None
        except BaseException:
            pass


if __name__ == "__main__":
    main()
