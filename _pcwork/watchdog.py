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




def cleanup_images(days=3):
    """删除「上传了但从没保存成错题」且超过 N 天的孤儿图片。"""
    try:
        import glob as _glob
        import json as _json
        ep = os.path.join(DATA, "errors.jsonl")
        used = set()
        if os.path.exists(ep):
            with io.open(ep, encoding="utf-8-sig") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        e = _json.loads(line)
                    except BaseException:
                        continue
                    for im in (e.get("images") or []):
                        if isinstance(im, str):
                            used.add(im)
        d = os.path.join(DATA, "images")
        if not os.path.isdir(d):
            return 0
        n = 0
        for fp in _glob.glob(os.path.join(d, "*")):
            fn = os.path.basename(fp)
            if fn in used:
                continue
            try:
                if time.time() - os.path.getmtime(fp) > days * 86400:
                    os.remove(fp)
                    n += 1
            except BaseException:
                pass
        if n:
            log("清理孤儿图片 %d 张" % n)
        return n
    except BaseException:
        return 0




_LOCK_SOCK = None


def acquire_lock():
    """单实例：绑定本地 8768 成功 = 我是唯一守护。"""
    global _LOCK_SOCK
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        # Windows 上必须用 EXCLUSIVEADDRUSE，SO_REUSEADDR 会允许多个进程绑同一端口
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        except BaseException:
            pass
        s.bind(("127.0.0.1", 8768))
        s.listen(1)
        _LOCK_SOCK = s
        return True
    except BaseException:
        return False




def cleanup_empty(days=1):
    """清理完全空白的「待分类」错题（不会有内容丢失的风险）。"""
    try:
        ep = os.path.join(DATA, "errors.jsonl")
        if not os.path.exists(ep):
            return 0
        now = time.time()
        keep, n = [], 0
        with io.open(ep, encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                except BaseException:
                    keep.append(line)
                    continue
                empty = not any(str(e.get(k) or "").strip() for k in
                                ("original", "mistake", "idea", "answer"))
                empty = empty and not (e.get("images") or [])
                old = (now - (e.get("timestamp") or 0) / 1000.0) > days * 86400
                if empty and old and (e.get("subject") in ("待分类", "未分类", "")):
                    n += 1
                    continue
                keep.append(json.dumps(e, ensure_ascii=False))
        if n:
            tmp = ep + ".tmp"
            with io.open(tmp, "w", encoding="utf-8") as f:
                f.write("\n".join(keep) + "\n")
            os.replace(tmp, ep)
            log("清理空白残留错题 %d 条" % n)
        return n
    except BaseException:
        return 0


def main():
    if not acquire_lock():
        return          # 已有守护在跑，直接退出
    log("守护启动")
    while True:
        try:
            if not port_open():
                start_server()
                time.sleep(8)
            backup_once()
            cleanup_images()
            cleanup_empty()
        except BaseException as e:
            log("循环异常 %s" % e)
        time.sleep(300)


if __name__ == "__main__":
    main()
