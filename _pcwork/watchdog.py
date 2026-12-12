# -*- coding: utf-8 -*-
"""池鱼错题 · 常驻守护

干两件事：
1. 保持「电脑工作台」服务一直活着（挂了 5 分钟内自动拉起）
2. 每天自动备份一次错题数据（保留最近 30 份）
"""
import io
import os
import socket
import subprocess
import sys
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, "data")
BACKUP_DIR = os.path.join(DATA, "backups")
PORT = 8766
LOG = os.path.join(HERE, "_watchdog.log")
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def log(msg):
    try:
        with io.open(LOG, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except BaseException:
        pass


def port_open(host="127.0.0.1", port=PORT, timeout=1.2):
    s = socket.socket()
    s.settimeout(timeout)
    try:
        return s.connect_ex((host, port)) == 0
    finally:
        try:
            s.close()
        except BaseException:
            pass


def start_server():
    log("服务未运行 → 启动 server.py")
    out = open(os.path.join(HERE, "_server.log"), "a", encoding="utf-8")
    subprocess.Popen(
        [sys.executable, os.path.join(HERE, "server.py")],
        cwd=HERE,
        stdout=out,
        stderr=subprocess.STDOUT,
        creationflags=CREATE_NO_WINDOW,
    )


def backup_once():
    """一天一份；没有今天的就建一份。"""
    try:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        today = time.strftime("%Y%m%d")
        for n in os.listdir(BACKUP_DIR):
            if n.startswith("backup_" + today):
                return None
        name = "backup_%s_%s.zip" % (today, time.strftime("%H%M%S"))
        path = os.path.join(BACKUP_DIR, name)
        tmp = path + ".tmp"
        _skip = {"backups", "textbooks", "textbook_index", "videos"}
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            for root, dirs, files in os.walk(DATA):
                parts = set(root.split(os.sep))
                if parts & _skip:
                    continue
                for f in files:
                    if f.startswith(".") or f.endswith(".tmp"):
                        continue
                    full = os.path.join(root, f)
                    try:
                        zf.write(full, os.path.relpath(full, DATA))
                    except BaseException:
                        pass
        os.replace(tmp, path)
        keep = sorted([x for x in os.listdir(BACKUP_DIR) if x.startswith("backup_")])
        for old in keep[:-30]:
            try:
                os.remove(os.path.join(BACKUP_DIR, old))
            except BaseException:
                pass
        log("已备份 " + name)
        return path
    except BaseException as e:
        log("备份失败 %s" % e)
        return None


def main():
    log("守护启动")
    while True:
        try:
            if not port_open():
                start_server()
                time.sleep(8)
            backup_once()
        except BaseException as e:
            log("循环异常 %s" % e)
        time.sleep(300)


if __name__ == "__main__":
    main()
