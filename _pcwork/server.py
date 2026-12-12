# -*- coding: utf-8 -*-
"""池鱼错题 · 电脑端工作台（本地 Web 服务）

一个本地 HTTP 服务，同时干三件事：
1. 提供电脑专用的 Web UI（不是照抄手机）
2. 提供局域网同步接口（手机 App 连过来就能传）
3. 提供排版/导出 PDF/Word

启动：python server.py [--dir DATA_DIR] [--port 8766]
"""
import argparse
import io
import json
import mimetypes
import os
import socket
import sys
import threading
import time
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import workbench as wb   # noqa: E402

try:
    import lan_sync
except BaseException:
    lan_sync = None

DATA_DIR = os.path.join(os.path.dirname(HERE), "data")
UI_FILE = os.path.join(HERE, "ui", "index.html")


# ---------- 数据 ----------
def _errs():
    rows = []
    p = os.path.join(DATA_DIR, "errors.jsonl")
    if not os.path.exists(p):
        return rows
    with io.open(p, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except BaseException:
                pass
    return rows


def _save_errs(rows):
    p = os.path.join(DATA_DIR, "errors.jsonl")
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = p + ".tmp"
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, p)


def _key(e):
    eid = str(e.get("event_id") or "")
    if eid:
        return "eid:" + eid
    return "sp:%s#%s" % (e.get("subject") or "", e.get("no") or "")


def _lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except BaseException:
        return "127.0.0.1"


def _title(e):
    for k in ("original", "question", "title", "q"):
        v = e.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return "（未填题干）"


def _payload():
    rows = _errs()
    rows.sort(key=lambda e: e.get("timestamp") or 0)
    subj_count = {}
    for e in rows:
        s = e.get("subject") or "未分类"
        subj_count[s] = subj_count.get(s, 0) + 1
    return {
        "errors": [
            {
                "id": _key(e),
                "no": e.get("no"),
                "subject": e.get("subject") or "",
                "title": _title(e),
                "mistake": e.get("mistake") or "",
                "idea": e.get("idea") or "",
                "answer": e.get("answer") or "",
                "status": e.get("status") or "未解决",
                "time": e.get("time") or "",
                "printed": bool(e.get("printed")),
                "tags": e.get("tags") or [],
                "images": [x for x in (e.get("images") or []) if isinstance(x, str)],
                "imgs": ["/img/" + x for x in (e.get("images") or []) if isinstance(x, str)],
            }
            for e in rows
        ],
        "subjects": subj_count,
        "total": len(rows),
        "lan_ip": _lan_ip(),
        "data_dir": DATA_DIR,
    }



# ---------- 图片 ----------
def _img_dir():
    d = os.path.join(DATA_DIR, "images")
    os.makedirs(d, exist_ok=True)
    return d


def _save_image(raw, name=""):
    import time as _t
    ext = ".jpg"
    ln = (name or "").lower()
    for e in (".jpg", ".jpeg", ".png", ".webp", ".bmp"):
        if ln.endswith(e):
            ext = ".jpg" if e == ".jpeg" else e
            break
    fn = "%d_%d%s" % (int(_t.time() * 1000), int(_t.time() * 7 % 1000), ext)
    p = os.path.join(_img_dir(), fn)
    with open(p, "wb") as f:
        f.write(raw)
    return fn


def _img_url(fn):
    """图片转成 data URI（http 预览和 file:// PDF 都能显示，且自动缩小）。"""
    try:
        import base64
        from PIL import Image
        p = os.path.join(_img_dir(), fn)
        if not os.path.exists(p):
            return ""
        im = Image.open(p).convert("RGB")
        w, h = im.size
        if w > 1400:
            im = im.resize((1400, int(h * 1400.0 / w)), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=82)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except BaseException:
        return ""


def _attach_img_urls(rows):
    for e in rows:
        imgs = e.get("images") or []
        if isinstance(imgs, list) and imgs:
            e["_img_urls"] = [_img_url(x) for x in imgs if x]


# ---------- 新建错题 ----------
def _new_error(fields):
    import time as _t
    rows = _errs()
    no = 1
    for e in rows:
        try:
            no = max(no, int(e.get("no") or 0) + 1)
        except BaseException:
            pass
    rec = {
        "type": "error",
        "no": no,
        "subject": fields.get("subject") or "",
        "original": fields.get("original") or "",
        "mistake": fields.get("mistake") or "",
        "idea": fields.get("idea") or "",
        "answer": fields.get("answer") or "",
        "images": fields.get("images") or [],
        "status": fields.get("status") or "未解决",
        "timestamp": int(_t.time() * 1000),
        "time": _t.strftime("%Y-%m-%d %H:%M"),
        "event_id": "pc-%d" % int(_t.time() * 1000),
    }
    rows.append(rec)
    _save_errs(rows)
    return rec


# ---------- 笔记本 ----------
def _notes_path():
    return os.path.join(DATA_DIR, "notes.jsonl")


def _notes():
    rows = []
    p = _notes_path()
    if not os.path.exists(p):
        return rows
    with io.open(p, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except BaseException:
                pass
    rows.sort(key=lambda x: x.get("timestamp") or 0)
    return rows


def _save_notes(rows):
    p = _notes_path()
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = p + ".tmp"
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, p)


def _note_payload():
    rows = _notes()
    out = []
    for n in rows:
        out.append({
            "id": str(n.get("event_id") or ("n-%s" % (n.get("timestamp") or 0))),
            "subject": n.get("subject") or "",
            "content": n.get("content") or "",
            "tags": n.get("tags") or [],
            "time": n.get("time") or "",
        })
    return {"notes": out, "total": len(out)}

# ---------- 导出 ----------
def _opts(q):
    def g(k, d=""):
        v = q.get(k, [d])
        return v[0] if v else d
    mode = g("mode", "remind")
    per_page = int(g("per_page", "0") or 0)
    bind = float(g("bind", "20") or 20)
    subject = g("subject", "全部")
    only_unprinted = g("unprinted", "1") == "1"
    rows = _errs()
    if subject and subject != "全部":
        rows = [e for e in rows if (e.get("subject") or "") == subject]
    if only_unprinted:
        rows = [e for e in rows if not e.get("printed")]
    rows.sort(key=lambda e: e.get("timestamp") or 0)
    for e in rows:
        e["_eid"] = _key(e)
    return rows, mode, per_page, bind, subject


def _html(q):
    rows, mode, per_page, bind, subject = _opts(q)
    _attach_img_urls(rows)
    lay = wb.Layout(bind_mm=bind, mode=mode, per_page=per_page)
    name = {"remind": "提醒卡", "answer": "答案版", "question": "题目版"}.get(mode, "提醒卡")
    inter = q.get("interactive", ["0"])[0] == "1"
    return wb.build_html(rows, "错题卡", mode, per_page, lay, "%s · %s" % (subject, name), inter)


def _mark_printed(rows):
    if not rows:
        return
    keys = set(_key(e) for e in rows)
    allrows = _errs()
    for e in allrows:
        if _key(e) in keys:
            e["printed"] = True
            e["printed_at"] = time.strftime("%Y-%m-%d %H:%M")
    _save_errs(allrows)


def _pdf(q):
    rows, mode, per_page, bind, subject = _opts(q)
    _attach_img_urls(rows)
    lay = wb.Layout(bind_mm=bind, mode=mode, per_page=per_page)
    name = {"remind": "提醒卡", "answer": "答案版", "question": "题目版"}.get(mode, "提醒卡")
    html = wb.build_html(rows, "错题卡", mode, per_page, lay, "%s · %s" % (subject, name))
    tmp = os.path.join(HERE, "_tmp_%d.pdf" % int(time.time() * 1000))
    wb.html_to_pdf(html, tmp)
    with open(tmp, "rb") as f:
        data = f.read()
    try:
        os.remove(tmp)
    except BaseException:
        pass
    if q.get("mark_printed", ["1"])[0] == "1":
        _mark_printed(rows)
    return data


def _docx(q):
    rows, mode, per_page, bind, subject = _opts(q)
    name = {"remind": "提醒卡", "answer": "答案版", "question": "题目版"}.get(mode, "提醒卡")
    tmp = os.path.join(HERE, "_tmp_%d.docx" % int(time.time() * 1000))
    wb.export_docx(rows, "%s · %s" % (subject, name), mode, tmp)
    with open(tmp, "rb") as f:
        data = f.read()
    try:
        os.remove(tmp)
    except BaseException:
        pass
    return data




# ---------- UDP 广播信标 ----------
BEACON_PORT = 8767


def _beacon_loop(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    except BaseException:
        pass
    while True:
        try:
            msg = json.dumps({"app": "chiyu-pc", "port": port, "ip": _lan_ip()}).encode("utf-8")
            s.sendto(msg, ("255.255.255.255", BEACON_PORT))
        except BaseException:
            pass
        time.sleep(2)


# ---------- 手机上传页面 ----------
PHONE_HTML = """<!doctype html><html lang=zh><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<meta name="theme-color" content="#0F1017">
<link rel="manifest" href="/phone/manifest.json">
<link rel="icon" href="/phone/icon.png">
<title>池鱼拍照</title>
<style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{overflow-x:hidden}
body{margin:0;background:#0F1017;color:#E8EBF5;font:16px/1.6 -apple-system,"Microsoft YaHei",sans-serif;
  padding:14px;min-height:100vh;max-width:100%}
h1{font-size:20px;margin:2px 0 2px}
.status{display:flex;align-items:center;gap:8px;font-size:13px;color:#8B93A7;margin-bottom:12px}
.dot{width:9px;height:9px;border-radius:50%;background:#EF5350}
.dot.on{background:#9ECE6A}
#liveBox{display:none}
video{width:100%;border-radius:16px;background:#000;max-height:56vh;object-fit:cover}
.shutter{display:flex;width:100%;align-items:center;justify-content:center;gap:10px;height:80px;
  border-radius:18px;background:#1781FF;color:#fff;font-size:22px;font-weight:700;margin-top:12px;
  border:0;font-family:inherit;cursor:pointer;box-shadow:0 8px 24px rgba(23,129,255,.3)}
.shutter:active{transform:scale(.985)}
.big{display:flex;width:100%;max-width:100%;align-items:center;justify-content:center;gap:10px;height:92px;
  border-radius:20px;background:#1781FF;color:#fff;font-size:23px;font-weight:700;
  margin-bottom:14px;cursor:pointer;box-shadow:0 8px 24px rgba(23,129,255,.28)}
.big.alt{background:#1D2030;border:1px solid #2A3040;color:#DCE6FF;box-shadow:none;height:80px;font-size:20px}
.big:active{transform:scale(.985)}
#log{margin-top:10px;font-size:14px;color:#8B93A7;min-height:22px}
.list{margin-top:10px}
.item{display:flex;align-items:center;gap:12px;background:#171926;border:1px solid #262A3A;
  border-radius:14px;padding:9px;margin-top:9px;font-size:13px}
.item img{width:52px;height:52px;object-fit:cover;border-radius:10px;background:#0b0c11}
.item .nm{color:#C9D2E6;word-break:break-all}
.item .ok{color:#9ECE6A;font-size:12px}
</style></head><body>
<h1>池鱼拍照</h1>
<div class=status><span class=dot id=dot></span><span id=st>正在连接电脑…</span></div>

<div id="liveBox">
  <video id=live playsinline autoplay muted></video>
  <button class=shutter id=shutter>📷 拍一张（可连拍）</button>
</div>
<div id="fallbackBox">
  <label class=big>📷 拍照<input id=f1 type=file accept="image/*" capture=environment hidden></label>
  <label class="big alt">🖼 从相册选（可多选）<input id=f2 type=file accept="image/*" multiple hidden></label>
</div>

<div id=log></div>
<div class=list id=list></div>
<script>
const log = document.getElementById('log');
const dot = document.getElementById('dot');
const st = document.getElementById('st');
const list = document.getElementById('list');
let sent = 0;

function setStatus(ok, txt) {
  dot.className = 'dot' + (ok ? ' on' : '');
  st.textContent = txt;
}
(async () => {
  try {
    const r = await fetch('/api/state', { cache: 'no-store' });
    const j = await r.json();
    setStatus(true, '已连接电脑 · 电脑里有 ' + j.total + ' 道错题');
  } catch (e) { setStatus(false, '没连上电脑（检查是否同一 Wi-Fi）'); }
})();

async function sendBlob(blob, name) {
  log.textContent = '⏳ 正在传…';
  try {
    const r = await fetch('/api/upload?name=' + encodeURIComponent(name) + '&src=phone',
                         { method: 'POST', body: blob });
    const j = await r.json();
    if (j.ok) {
      sent++;
      log.textContent = '✅ 已传 ' + sent + ' 张，电脑上已收到';
      const d = document.createElement('div');
      d.className = 'item';
      d.innerHTML = '<img src="' + j.url + '"><div><div class=nm>' + name +
        '</div><div class=ok>已发送到电脑</div></div>';
      list.insertBefore(d, list.firstChild);
      try { navigator.vibrate && navigator.vibrate(40); } catch (e) {}
    } else { log.textContent = '❌ 上传失败'; }
  } catch (e) { log.textContent = '❌ 连不上电脑：' + e; setStatus(false, '连接中断'); }
}

// 实时相机（能连拍）；不支持就退回系统相机
(async () => {
  try {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw new Error('no media');
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: { ideal: 'environment' }, width: { ideal: 1280 } }, audio: false
    });
    const v = document.getElementById('live');
    v.srcObject = stream;
    await v.play();
    document.getElementById('liveBox').style.display = 'block';
    document.getElementById('fallbackBox').style.display = 'none';
  } catch (e) {
    /* 保留系统相机兜底 */
  }
})();

document.getElementById('shutter').onclick = () => {
  const v = document.getElementById('live');
  if (!v.videoWidth) return;
  const c = document.createElement('canvas');
  c.width = v.videoWidth;
  c.height = v.videoHeight;
  c.getContext('2d').drawImage(v, 0, 0, c.width, c.height);
  c.toBlob((b) => sendBlob(b, 'shot_' + Date.now() + '.jpg'), 'image/jpeg', 0.88);
};

const f1 = document.getElementById('f1');
const f2 = document.getElementById('f2');
f1.onchange = () => { if (f1.files && f1.files.length) sendBlob(f1.files[0], f1.files[0].name); f1.value = ''; };
f2.onchange = () => {
  for (const f of (f2.files || [])) sendBlob(f, f.name);
  f2.value = '';
};
</script></body></html>"""

PHONE_MANIFEST = """{
  "name": "池鱼拍照",
  "short_name": "池鱼拍照",
  "start_url": "/phone",
  "display": "standalone",
  "background_color": "#0F1017",
  "theme_color": "#0F1017",
  "icons": [
    { "src": "/phone/icon.png", "sizes": "192x192", "type": "image/png" },
    { "src": "/phone/icon.png", "sizes": "512x512", "type": "image/png" }
  ]
}"""


def _phone_icon_png():
    try:
        from PIL import Image, ImageDraw
        im = Image.new("RGBA", (192, 192), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.ellipse((0, 0, 191, 191), fill=(23, 129, 255, 255))
        d.rounded_rectangle((48, 68, 144, 132), radius=12, fill=(255, 255, 255, 255))
        d.rounded_rectangle((78, 54, 114, 74), radius=6, fill=(255, 255, 255, 255))
        d.ellipse((80, 84, 112, 116), fill=(23, 129, 255, 255))
        d.ellipse((86, 90, 106, 110), fill=(255, 255, 255, 255))
        import io as _io
        buf = _io.BytesIO()
        im.save(buf, format="PNG")
        return buf.getvalue()
    except BaseException:
        return b""


PHONE_MANIFEST = """{
  "name": "池鱼拍照",
  "short_name": "池鱼拍照",
  "start_url": "/phone",
  "display": "standalone",
  "background_color": "#0F1017",
  "theme_color": "#0F1017",
  "icons": [
    { "src": "/phone/icon.png", "sizes": "192x192", "type": "image/png" },
    { "src": "/phone/icon.png", "sizes": "512x512", "type": "image/png" }
  ]
}"""


def _phone_icon_png():
    """生成一个 192 的圆形相机图标（蓝底白相机）。"""
    try:
        from PIL import Image, ImageDraw
        im = Image.new("RGBA", (192, 192), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.ellipse((0, 0, 191, 191), fill=(23, 129, 255, 255))
        d.rounded_rectangle((48, 68, 144, 132), radius=12, fill=(255, 255, 255, 255))
        d.rounded_rectangle((78, 54, 114, 74), radius=6, fill=(255, 255, 255, 255))
        d.ellipse((80, 84, 112, 116), fill=(23, 129, 255, 255))
        d.ellipse((86, 90, 106, 110), fill=(255, 255, 255, 255))
        import io as _io
        buf = _io.BytesIO()
        im.save(buf, format="PNG")
        return buf.getvalue()
    except BaseException:
        return b""



def _pending_images():
    """images 目录里还没被任何错题引用的图片（最近 30 分钟）。"""
    import time as _t
    used = set()
    for e in _errs():
        for x in (e.get("images") or []):
            if isinstance(x, str):
                used.add(x)
    out = []
    try:
        d = _img_dir()
        now = _t.time()
        for fn in os.listdir(d):
            if fn.startswith(".") or fn in used:
                continue
            p = os.path.join(d, fn)
            try:
                mt = os.path.getmtime(p)
            except BaseException:
                continue
            if now - mt > 1800:
                continue
            out.append({"file": fn, "url": "/img/" + fn, "mtime": int(mt)})
    except BaseException:
        pass
    out.sort(key=lambda x: x["mtime"], reverse=True)
    return out[:40]


def _qr_png(text):
    try:
        import qrcode
        import io as _io
        img = qrcode.make(text)
        buf = _io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    except BaseException:
        return b""

# ---------- 开机自启 ----------
def _startup_dir():
    return os.path.join(os.environ.get("APPDATA", ""),
                        r"Microsoft\Windows\Start Menu\Programs\Startup")


def _autostart_file():
    return os.path.join(_startup_dir(), "池鱼错题工作台.vbs")


def _autostart_on():
    return os.path.exists(_autostart_file())


def _set_autostart(on):
    p = _autostart_file()
    if on:
        d = _startup_dir()
        os.makedirs(d, exist_ok=True)
        bat = os.path.join(HERE, "启动电脑工作台.bat")
        vbs = ('Set s = CreateObject("WScript.Shell")\r\n'
               's.Run """" & "%s" & """", 0, False\r\n' % bat)
        with io.open(p, "w", encoding="utf-8") as f:
            f.write(vbs)
    else:
        if os.path.exists(p):
            os.remove(p)
    return _autostart_on()

# ---------- 服务 ----------
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, data, ctype="application/json; charset=utf-8", code=200, extra=None):
        if isinstance(data, str):
            data = data.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(data)
        except BaseException:
            pass

    def _json(self, obj, code=200):
        self._send(json.dumps(obj, ensure_ascii=False), code=code)

    def _body(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        return self.rfile.read(n) if n else b""

    # -------- GET --------
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        p = u.path
        try:
            if p in ("/", "/index.html"):
                if os.path.exists(UI_FILE):
                    with open(UI_FILE, "rb") as f:
                        self._send(f.read(), "text/html; charset=utf-8", 200, {"Cache-Control": "no-store, must-revalidate"})
                else:
                    self._send("<h1>缺少 ui/index.html</h1>", "text/html; charset=utf-8", 500)
            elif p == "/api/state":
                self._json(_payload())
            elif p == "/api/autostart":
                self._json({"ok": True, "on": _autostart_on()})
            elif p == "/preview":
                self._send(_html(q), "text/html; charset=utf-8")
            elif p == "/export/pdf":
                data = _pdf(q)
                fname = urllib.parse.quote("错题卡.pdf")
                self._send(data, "application/pdf", 200,
                           {"Content-Disposition": "attachment; filename*=UTF-8''%s" % fname})
            elif p == "/export/docx":
                data = _docx(q)
                fname = urllib.parse.quote("错题卡.docx")
                self._send(data, "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                           200, {"Content-Disposition": "attachment; filename*=UTF-8''%s" % fname})
            elif p == "/lan/info":
                self._json({"ok": True, "name": "池鱼Study电脑端", "errors": len(_errs()), "ip": _lan_ip()})
            elif p == "/lan/export":
                self._send(lan_sync.build_zip(DATA_DIR) if lan_sync else b"", "application/zip")
            elif p in ("/phone", "/phone/"):
                self._send(PHONE_HTML, "text/html; charset=utf-8", 200, {"Cache-Control": "no-store, must-revalidate"})
            elif p == "/phone/manifest.json":
                self._send(PHONE_MANIFEST, "application/manifest+json; charset=utf-8")
            elif p == "/phone/icon.png":
                self._send(_phone_icon_png(), "image/png")
            elif p == "/api/notes":
                self._json(_note_payload())
            elif p == "/api/pending":
                self._json({"files": _pending_images()})
            elif p == "/qr.png":
                q = urllib.parse.parse_qs(u.query)
                txt = (q.get("text") or [""])[0]
                data = _qr_png(txt)
                if data:
                    self._send(data, "image/png")
                else:
                    self._json({"error": "qr unavailable"}, 500)
            elif p.startswith("/img/"):
                fn = urllib.parse.unquote(p[5:])
                fp = os.path.join(_img_dir(), fn)
                if os.path.exists(fp):
                    ct = mimetypes.guess_type(fp)[0] or "image/jpeg"
                    with open(fp, "rb") as f:
                        self._send(f.read(), ct)
                else:
                    self._json({"error": "not found"}, 404)
            elif p == "/favicon.ico":
                self._send(b"", "image/x-icon", 204)
            else:
                self._json({"error": "not found"}, 404)
        except BaseException as ex:
            self._json({"error": str(ex)}, 500)

    # -------- POST --------
    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        p = u.path
        try:
            body = self._body()
            if p == "/api/update":
                obj = json.loads(body.decode("utf-8") or "{}")
                eid = obj.get("id")
                fields = obj.get("fields") or {}
                rows = _errs()
                for e in rows:
                    if _key(e) == eid:
                        for k, v in fields.items():
                            if k in ("subject", "original", "mistake", "idea",
                                     "answer", "status", "no"):
                                e[k] = v
                        if "status" in fields:
                            e["status"] = fields["status"]
                        break
                _save_errs(rows)
                self._json({"ok": True})
            elif p == "/api/delete":
                obj = json.loads(body.decode("utf-8") or "{}")
                eid = obj.get("id")
                rows = [e for e in _errs() if _key(e) != eid]
                _save_errs(rows)
                self._json({"ok": True, "total": len(rows)})
            elif p == "/api/autostart":
                obj = json.loads(body.decode("utf-8") or "{}")
                on = _set_autostart(bool(obj.get("on")))
                self._json({"ok": True, "on": on})
            elif p == "/api/cardheight":
                obj = json.loads(body.decode("utf-8") or "{}")
                eid = obj.get("id")
                h = float(obj.get("h") or 0)
                rows = _errs()
                for e in rows:
                    if _key(e) == eid:
                        e["card_h"] = h
                        break
                _save_errs(rows)
                self._json({"ok": True, "h": h})
            elif p == "/api/notes/add":
                obj = json.loads(body.decode("utf-8") or "{}")
                import time as _t
                rows = _notes()
                rows.append({
                    "type": "note",
                    "subject": obj.get("subject") or "",
                    "content": obj.get("content") or "",
                    "tags": obj.get("tags") or [],
                    "timestamp": int(_t.time() * 1000),
                    "time": _t.strftime("%Y-%m-%d %H:%M"),
                    "event_id": "npc-%d" % int(_t.time() * 1000),
                })
                _save_notes(rows)
                self._json({"ok": True})
            elif p == "/api/notes/delete":
                obj = json.loads(body.decode("utf-8") or "{}")
                nid = obj.get("id")
                rows = [n for n in _notes() if str(n.get("event_id")) != str(nid)]
                _save_notes(rows)
                self._json({"ok": True})
            elif p == "/api/export/archive":
                rows = _errs()
                lines = ["# 池鱼错题本档案\n"]
                for e in rows:
                    lines.append("## %03d %s %s" % (int(e.get("no") or 0), e.get("subject") or "", e.get("status") or ""))
                    lines.append("- 题干：" + (e.get("original") or ""))
                    if e.get("mistake"):
                        lines.append("- 错因：" + e.get("mistake"))
                    if e.get("idea"):
                        lines.append("- 我的理解：" + e.get("idea"))
                    if e.get("answer"):
                        lines.append("- 答案：" + e.get("answer"))
                    lines.append("")
                data = "\n".join(lines).encode("utf-8")
                self._send(data, "text/markdown; charset=utf-8", 200,
                           {"Content-Disposition": "attachment; filename*=UTF-8''%s" % urllib.parse.quote("错题档案.md")})
            elif p == "/api/upload":
                q = urllib.parse.parse_qs(u.query)
                name = (q.get("name") or [""])[0]
                fn = _save_image(body, name)
                self._json({"ok": True, "file": fn, "url": "/img/" + fn})
            elif p == "/api/create":
                obj = json.loads(body.decode("utf-8") or "{}")
                rec = _new_error(obj)
                self._json({"ok": True, "no": rec["no"]})
            elif p == "/api/printed":
                obj = json.loads(body.decode("utf-8") or "{}")
                eid = obj.get("id")
                val = bool(obj.get("value"))
                rows = _errs()
                for e in rows:
                    if _key(e) == eid:
                        e["printed"] = val
                        if val:
                            e["printed_at"] = time.strftime("%Y-%m-%d %H:%M")
                        else:
                            e.pop("printed_at", None)
                        break
                _save_errs(rows)
                self._json({"ok": True})
            elif p == "/lan/import":
                if not lan_sync:
                    self._json({"error": "同步模块不可用"}, 500)
                    return
                res = lan_sync.merge_zip(body, DATA_DIR)
                self._json(res)
            else:
                self._json({"error": "not found"}, 404)
        except BaseException as ex:
            self._json({"error": str(ex)}, 500)


def main():
    global DATA_DIR
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=None)
    ap.add_argument("--port", type=int, default=8766)
    a = ap.parse_args()
    if a.dir:
        DATA_DIR = os.path.abspath(a.dir)
    os.makedirs(DATA_DIR, exist_ok=True)
    srv = ThreadingHTTPServer(("0.0.0.0", a.port), H)
    threading.Thread(target=_beacon_loop, args=(a.port,), daemon=True).start()
    ip = _lan_ip()
    print("=" * 56)
    print("  池鱼错题 · 电脑工作台")
    print("=" * 56)
    print("  本机打开：  http://127.0.0.1:%d" % a.port)
    print("  局域网地址：http://%s:%d   （手机同步用这个）" % (ip, a.port))
    print("  数据目录：  %s" % DATA_DIR)
    print("  按 Ctrl+C 退出")
    print("=" * 56)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("已退出")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
