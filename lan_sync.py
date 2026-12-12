# -*- coding: utf-8 -*-
"""池鱼Study · 局域网同步

电脑上跑同一个 App，手机连过来一键同步错题（不需要数据线/网盘）。

- 电脑端：点「开启同步服务」→ 监听 0.0.0.0:8766，显示局域网 IP
- 手机端：填电脑 IP → 点「同步」→ 双向合并
- 合并规则：按 event_id 去重；同一条取「字段更全 / 时间更新」的
- 图片：本地没有的才复制，不覆盖
"""
import http.server
import io
import json
import os
import socket
import threading
import urllib.request
import zipfile

LAN_PORT = 8766
CORE_FILES = ("errors.jsonl", "notes.jsonl", "sentences.jsonl", "vocabulary.jsonl")
SERVER = {"srv": None, "port": LAN_PORT}


# ---------- 工具 ----------
def lan_ip():
    """尽量拿到本机局域网 IPv4"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except BaseException:
        return "127.0.0.1"


def _read_jsonl(path):
    out = []
    if not os.path.exists(path):
        return out
    with io.open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except BaseException:
                pass
    return out


def _write_jsonl(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def _key(e):
    eid = str(e.get("event_id") or "")
    if eid:
        return "eid:" + eid
    return "sp:%s#%s" % (e.get("subject") or "", e.get("no") or "")


def _rich(e):
    return sum(1 for v in e.values() if v not in (None, "", [], {}))


def _better(a, b):
    ra, rb = _rich(a), _rich(b)
    if ra != rb:
        return b if rb > ra else a
    return b if (b.get("timestamp") or 0) > (a.get("timestamp") or 0) else a


def merge_rows(local, remote):
    by = {}
    for e in local:
        by[_key(e)] = e
    added = 0
    for e in remote:
        k = _key(e)
        if k not in by:
            by[k] = e
            added += 1
        else:
            by[k] = _better(by[k], e)
    return list(by.values()), added


# ---------- 打包 / 合并 ----------
def build_zip(data_dir):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(data_dir):
            for f in files:
                if f.startswith(".") or f.endswith(".tmp"):
                    continue
                full = os.path.join(root, f)
                arc = os.path.relpath(full, data_dir)
                try:
                    zf.write(full, arc)
                except BaseException:
                    pass
    return buf.getvalue()


def merge_zip(zip_bytes, data_dir):
    os.makedirs(data_dir, exist_ok=True)
    z = zipfile.ZipFile(io.BytesIO(zip_bytes))
    names = set(z.namelist())
    added_total = 0
    for name in CORE_FILES:
        if name not in names:
            continue
        local = _read_jsonl(os.path.join(data_dir, name))
        remote = []
        for line in z.read(name).decode("utf-8", "ignore").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                remote.append(json.loads(line))
            except BaseException:
                pass
        merged, added = merge_rows(local, remote)
        _write_jsonl(os.path.join(data_dir, name), merged)
        added_total += added
    copied = 0
    for n in z.namelist():
        if n.endswith("/") or n in CORE_FILES or n == "manifest.json":
            continue
        dst = os.path.join(data_dir, n)
        if os.path.exists(dst):
            continue
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as f:
                f.write(z.read(n))
            copied += 1
        except BaseException:
            pass
    total = len(_read_jsonl(os.path.join(data_dir, "errors.jsonl")))
    return {"added": added_total, "total": total, "files": copied}


# ---------- 服务端 ----------
def start_server(data_dir, port=None):
    port = int(port or LAN_PORT)
    if SERVER["srv"] is not None:
        return {"ok": True, "ip": lan_ip(), "port": SERVER["port"], "already": True}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, obj, code=200):
            try:
                b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
            except BaseException:
                pass

        def do_GET(self):
            p = self.path.split("?")[0]
            if p == "/lan/info":
                n = len(_read_jsonl(os.path.join(data_dir, "errors.jsonl")))
                self._json({"ok": True, "name": "池鱼Study", "errors": n, "ip": lan_ip()})
            elif p == "/lan/export":
                try:
                    data = build_zip(data_dir)
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except BaseException as ex:
                    self._json({"error": str(ex)}, 500)
            else:
                self._json({"error": "not found"}, 404)

        def do_POST(self):
            p = self.path.split("?")[0]
            if p != "/lan/import":
                self._json({"error": "not found"}, 404)
                return
            try:
                n = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(n) if n else b""
                res = merge_zip(body, data_dir)
                self._json(res)
            except BaseException as ex:
                self._json({"error": str(ex)}, 500)

    srv = http.server.ThreadingHTTPServer(("0.0.0.0", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    SERVER["srv"] = srv
    SERVER["port"] = port
    return {"ok": True, "ip": lan_ip(), "port": port}


def stop_server():
    srv = SERVER.get("srv")
    if srv is not None:
        try:
            srv.shutdown()
        except BaseException:
            pass
        SERVER["srv"] = None


# ---------- 客户端 ----------
def info(host, port=None, timeout=6):
    port = int(port or LAN_PORT)
    with urllib.request.urlopen("http://%s:%d/lan/info" % (host, port), timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def push(host, port, data_dir, timeout=60):
    port = int(port or LAN_PORT)
    data = build_zip(data_dir)
    req = urllib.request.Request("http://%s:%d/lan/import" % (host, port), data=data, method="POST")
    req.add_header("Content-Type", "application/zip")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def pull(host, port, data_dir, timeout=60):
    port = int(port or LAN_PORT)
    with urllib.request.urlopen("http://%s:%d/lan/export" % (host, port), timeout=timeout) as r:
        data = r.read()
    return merge_zip(data, data_dir)


def sync_both(host, port, data_dir, timeout=60):
    """双向：先拉对方 → 再推自己（推完对方也全了）"""
    r1 = pull(host, port, data_dir, timeout)
    r2 = push(host, port, data_dir, timeout)
    return {"pulled": r1, "pushed": r2}


# ---------- 自动发现（无感互联） ----------
DISCOVER_CACHE = {"host": None, "ts": 0}


def discover(port=None, timeout=0.4):
    """扫本网段找运行着「池鱼Study电脑端」的机器。

    返回 {"host": "192.168.1.5", "info": {...}}；找不到返回 {"host": None}。
    结果缓存 60 秒，避免每次同步都扫。
    """
    import time as _time
    port = int(port or LAN_PORT)
    if DISCOVER_CACHE["host"] and (_time.time() - DISCOVER_CACHE["ts"] < 60):
        return {"host": DISCOVER_CACHE["host"], "info": None, "cached": True}
    my = lan_ip()
    if not my or my.startswith("127."):
        return {"host": None}
    base = my.rsplit(".", 1)[0]
    found = {"host": None}
    lock = threading.Lock()

    def probe(i):
        host = "%s.%d" % (base, i)
        s = None
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(timeout)
            if s.connect_ex((host, port)) == 0:
                with lock:
                    if found["host"] is None:
                        found["host"] = host
        except BaseException:
            pass
        finally:
            try:
                if s:
                    s.close()
            except BaseException:
                pass

    # 分批并发扫 1..254
    for start in range(1, 255, 64):
        ths = []
        for i in range(start, min(start + 64, 255)):
            th = threading.Thread(target=probe, args=(i,), daemon=True)
            th.start()
            ths.append(th)
        for th in ths:
            th.join(timeout + 0.15)
        if found["host"]:
            break
    if found["host"]:
        DISCOVER_CACHE["host"] = found["host"]
        DISCOVER_CACHE["ts"] = _time.time()
        return {"host": found["host"], "info": None}
    return {"host": None}
