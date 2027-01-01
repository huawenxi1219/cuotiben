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

try:
    sys.stdout.reconfigure(line_buffering=True)
except BaseException:
    pass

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

# 所有「读-改-写」数据文件的操作都串行化，避免并发丢数据/写坏文件
_DATA_LOCK = threading.Lock()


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
    tmp = p + ".%d.tmp" % threading.get_ident()
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, p)


def _uid(prefix="pc"):
    import uuid
    return "%s-%s" % (prefix, uuid.uuid4().hex[:16])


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
                "code": e.get("code") or _make_code(e.get("subject"), e.get("no") or 0),
                "subject": e.get("subject") or "",
                "title": _title(e),
                "mistake": e.get("mistake") or "",
                "idea": e.get("idea") or "",
                "answer": e.get("answer") or "",
                "status": e.get("status") or "未解决",
                "time": e.get("time") or "",
                "printed": bool(e.get("printed")),
                "tags": e.get("tags") or [],
                "block_w": e.get("block_w") or 0,
                "block_h": e.get("block_h") or 0,
                "cols": e.get("cols") or 1,
                "hide": e.get("hide") or [],
                "field_h": e.get("field_h") or {},
                "page_code": e.get("page_code") or "",
                "field_images": e.get("field_images") or {},
                "field_imgs": {k: ["/img/" + x for x in (v or []) if isinstance(x, str)]
                               for k, v in (e.get("field_images") or {}).items()},
                "wide": e.get("wide") or "half",
                "images": [x for x in (e.get("images") or []) if isinstance(x, str)],
                "imgs": ["/img/" + x for x in (e.get("images") or []) if isinstance(x, str)],
                "figs": e.get("figs") or [],
                "show_photo": bool(e.get("show_photo")),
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
    import uuid
    fn = "%d_%s%s" % (int(_t.time() * 1000), uuid.uuid4().hex[:8], ext)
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
        fi = e.get("field_images") or {}
        if isinstance(fi, dict):
            e["_field_img_urls"] = {k: [_img_url(x) for x in (v or []) if x]
                                    for k, v in fi.items()}


# ---------- 新建错题 ----------
def _next_no(rows, subject):
    """同一学科内递增编号。"""
    mx = 0
    for e in rows:
        if (e.get("subject") or "") != (subject or ""):
            continue
        try:
            mx = max(mx, int(e.get("no") or 0))
        except BaseException:
            pass
    return mx + 1


def _free_no(rows, subject):
    """该学科里最小的空闲编号（改学科时复用空位，避免题号跳跃）。"""
    used = set()
    for e in rows:
        if (e.get("subject") or "") != (subject or ""):
            continue
        try:
            used.add(int(e.get("no") or 0))
        except BaseException:
            pass
    n = 1
    while n in used:
        n += 1
    return n


def _make_code(subject, no):
    sub = (subject or "待分类").strip() or "待分类"
    if sub in ("待分类", "未分类"):
        prefix = "T"
    elif len(sub) <= 2:
        prefix = sub
    else:
        prefix = sub[:2]
    return "%s-%03d" % (prefix, no if isinstance(no, int) else int(no or 0))


def _new_error(fields):
    import time as _t
    rows = _errs()
    subject = fields.get("subject") or "待分类"
    no = fields.get("no")
    if not no:
        no = _next_no(rows, subject)
    code = fields.get("code") or _make_code(subject, no)
    rec = {
        "type": "error",
        "no": no,
        "code": code,
        "subject": subject,
        "original": fields.get("original") or "",
        "mistake": fields.get("mistake") or "",
        "idea": fields.get("idea") or "",
        "answer": fields.get("answer") or "",
        "images": fields.get("images") or [],
        "wide": fields.get("wide") or "half",
        "status": fields.get("status") or "未解决",
        "timestamp": int(_t.time() * 1000),
        "time": _t.strftime("%Y-%m-%d %H:%M"),
        "event_id": _uid("pc"),
    }
    rows.append(rec)
    _save_errs(rows)
    return rec



TEST_SHEET = """<!doctype html><html><head><meta charset=utf-8><style>
@page{size:A4;margin:0}
*{box-sizing:border-box}
body{margin:0;font-family:"Microsoft YaHei",sans-serif;color:#000}
.page{width:210mm;height:297mm;padding:12mm;position:relative;page-break-after:always;overflow:hidden}
.page:last-child{page-break-after:auto}
.dm{position:absolute;font-size:8pt;color:#555}
.dm b{color:#000}
.dm-tl{left:10mm;top:10mm}.dm-tc{left:50%;top:10mm;transform:translateX(-50%)}
.dm-bl{left:10mm;bottom:20mm}.dm-br{right:10mm;bottom:18mm}
.db{color:#000;font-weight:800;font-size:9pt;border:0.6mm solid #000;border-radius:1mm;
    padding:1mm 2mm;text-align:center;line-height:1.2}
.mk{position:absolute;font-size:40pt;font-weight:800;line-height:1;text-align:center;color:#000}
.mk .shp{display:block;font-size:26pt;line-height:1.2;margin-top:1mm}
.mk-tl{left:24mm;top:28mm}.mk-tr{right:24mm;top:28mm}
.mk-bl{left:24mm;bottom:30mm}.mk-br{right:24mm;bottom:30mm}
.big{position:absolute;left:0;right:0;top:52mm;text-align:center;font-size:30pt;font-weight:800}
.sub{position:absolute;left:0;right:0;top:70mm;text-align:center;font-size:13pt;color:#333}
.box{position:absolute;left:18mm;right:18mm;top:92mm;border:0.8mm solid #000;border-radius:3mm;padding:6mm;font-size:11.5pt;line-height:1.9}
.bar{position:absolute;left:50%;transform:translateX(-50%);bottom:13mm;width:52mm;height:2mm;background:#000}
.cb{position:absolute;width:12mm;height:12mm;border:0 solid #000}
.cb-tl{left:9mm;top:9mm;border-left-width:1.2mm;border-top-width:1.2mm}
.cb-tr{right:9mm;top:9mm;border-right-width:1.2mm;border-top-width:1.2mm}
.cb-bl{left:9mm;bottom:9mm;border-left-width:1.2mm;border-bottom-width:1.2mm}
.cb-br{right:9mm;bottom:9mm;border-right-width:1.2mm;border-bottom-width:1.2mm}
</style></head><body>

<div class="page">
  <div class="dm dm-tl">此面 <b>正</b> · 总第 1 页</div>
  <div class="dm dm-tc">叠放：<b>小号在上</b></div>
  <div class="dm dm-bl">长边翻面</div>
  <div class="dm dm-br db">↓ 头朝下<br>这一边先送</div>
  <div class="mk mk-tl">1<span class="shp">■</span></div>
  <div class="mk mk-tr">2<span class="shp">●</span></div>
  <div class="mk mk-bl">3<span class="shp">▲</span></div>
  <div class="mk mk-br">4<span class="shp">◆</span></div>
  <div class="big">第 1 面 · 正面</div>
  <div class="sub">这一面朝上 = 纸放对了</div>
  <div class="box">
    四个角印着 <b>1■ 2● 3▲ 4◆</b>，黑白也能分清。<br><br>
    <b>怎么用：</b><br>
    ① 只打「奇数页」→ 出来这一张<br>
    ② 翻面放回去，打「偶数页」<br>
    ③ 看背面的 <b>1</b> 在哪个角：<br>
    　　<b>左上</b> = 完全正确 ✅<br>
    　　<b>右下</b> = 上下倒了 → 换另一边翻<br>
    　　<b>右上</b> = 左右镜像 → 翻完再转 180°<br>
    　　<b>左下</b> = 左右反了 → 换另一边翻
  </div>
  <div class="bar"></div><div class="cb cb-tl"></div><div class="cb cb-tr"></div><div class="cb cb-bl"></div><div class="cb cb-br"></div>
</div>

<div class="page">
  <div class="dm dm-tl">此面 <b>反</b> · 总第 2 页</div>
  <div class="dm dm-tc">叠放：<b>大号在上</b></div>
  <div class="dm dm-bl">长边翻面</div>
  <div class="dm dm-br db">↓ 头朝下<br>这一边先送</div>
  <div class="mk mk-tl">1<span class="shp">■</span></div>
  <div class="mk mk-tr">2<span class="shp">●</span></div>
  <div class="mk mk-bl">3<span class="shp">▲</span></div>
  <div class="mk mk-br">4<span class="shp">◆</span></div>
  <div class="big">第 2 面 · 背面</div>
  <div class="sub">如果这行字是正的、1 在左上 → 方向正确</div>
  <div class="box">
    <b>1 在左上</b>：完美，以后都这么放。<br>
    <b>1 在右下</b>（字倒着）：把纸上下翻过来再放。<br>
    <b>1 在右上</b>（字镜像）：翻面后转 180°。<br>
    <b>1 在左下</b>（字镜像+倒）：换另一边翻。<br><br>
    确定好之后告诉我，我把设置固定下来。
  </div>
  <div class="bar"></div><div class="cb cb-tl"></div><div class="cb cb-tr"></div><div class="cb cb-bl"></div><div class="cb cb-br"></div>
</div>

</body></html>"""


_MINI_CSS = """
@page{size:A4;margin:0}
*{box-sizing:border-box}
body{margin:0;font-family:"Microsoft YaHei",sans-serif;color:#000;background:#fff}
.page{width:210mm;height:297mm;position:relative;overflow:hidden;page-break-after:always;background:#fff}
.page:last-child{page-break-after:auto}
.n{position:absolute;left:0;right:0;top:50%;transform:translateY(-50%);text-align:center;
   font-size:150pt;font-weight:800;line-height:1}
.cap{position:absolute;left:0;right:0;top:32%;transform:translateY(-50%);text-align:center;
     font-size:11pt;color:#666}
.cap2{position:absolute;left:0;right:0;top:66%;text-align:center;font-size:14pt;color:#333}
/* 黑线在"上边"：这一边先送进打印机 */
.edge{position:absolute;left:0;right:0;top:6mm;height:1.6mm;background:#000}
.edgetip{position:absolute;left:0;right:0;top:9mm;text-align:center;font-size:11pt;font-weight:800}
/* 四角小标记 */
.c{position:absolute;font-size:11pt;color:#888}
.c1{left:14mm;top:26mm}.c2{right:14mm;top:26mm}.c3{left:14mm;bottom:16mm}.c4{right:14mm;bottom:16mm}
.mk{position:absolute;font-size:20pt;font-weight:800;color:#000}
.m1{left:14mm;top:34mm}.m2{right:14mm;top:34mm}.m3{left:14mm;bottom:24mm}.m4{right:14mm;bottom:24mm}
.dm{position:absolute;font-size:8pt;color:#555}
.dt{left:14mm;bottom:9mm}
"""


def _mini_page(n, total):
    side = "正" if n % 2 == 1 else "反"
    batch = "第一批（奇数页）" if n % 2 == 1 else "第二批（偶数页）"
    return (
        "<div class='page'>"
        "<div class='edge'></div>"
        "<div class='edgetip'>▲ 黑线这一边，先送进打印机 ▲</div>"
        "<div class='cap'>第 %d 面 / 共 %d 面 · %s</div>" % (n, total, batch)
        + "<div class='n'>%d</div>" % n
        + "<div class='cap2'>此面 <b>%s</b></div>" % side
        + "<div class='mk m1'>1</div><div class='mk m2'>2</div>"
          "<div class='mk m3'>3</div><div class='mk m4'>4</div>"
        + "<div class='dm dt'>四角 1 2 3 4 对得上 = 方向正确</div>"
          "</div>"
    )


def _mini_html(n_pages):
    head = ("<!doctype html><html><head><meta charset=utf-8><style>"
            + _MINI_CSS + "</style></head><body>")
    return head + "".join(_mini_page(i, n_pages) for i in range(1, n_pages + 1)) + "</body></html>"


_TEST_CARD_CSS = """
@page{size:A4;margin:0}
*{box-sizing:border-box}
body{margin:0;font-family:"Microsoft YaHei",sans-serif;color:#000;background:#fff}
.page{width:210mm;height:297mm;position:relative;overflow:hidden;page-break-after:always;background:#fff}
.page:last-child{page-break-after:auto}

/* 页眉 */
.head{position:absolute;left:40mm;right:24mm;top:13mm;display:flex;justify-content:space-between;
      align-items:flex-end;border-bottom:0.35mm solid #000;padding-bottom:1.2mm;font-size:11pt}
.head b{font-size:13pt}
.subj{position:absolute;right:9mm;top:9mm;border:0.45mm solid #000;border-radius:1mm;
      padding:0.8mm 2.5mm;font-size:9pt;font-weight:700}

/* 内容区（模拟错题卡片） */
.box{position:absolute;left:40mm;right:24mm;top:36mm;bottom:54mm;
     border:0.6mm solid #000;border-radius:2mm;padding:6mm;display:flex;
     flex-direction:column;justify-content:center;align-items:center;text-align:center}
.box .t{font-size:36pt;font-weight:800;letter-spacing:2mm}
.box .s{font-size:11pt;color:#444;margin-top:6mm;line-height:2}
.qno{position:absolute;left:3mm;top:3mm;font-size:9pt;font-weight:700}

/* 装订边 */
.bind{position:absolute;left:20mm;top:0;bottom:0;border-left:0.4mm dashed #666}
.bindt{position:absolute;left:6mm;top:50%;transform:rotate(-90deg);transform-origin:left top;
       font-size:8pt;color:#555;white-space:nowrap}

/* 页脚 */
.foot{position:absolute;left:40mm;right:24mm;bottom:9mm;text-align:center;font-size:9pt;color:#333}

/* 四角标记 */
.cb{position:absolute;width:12mm;height:12mm;border:0 solid #000}
.cb-tl{left:9mm;top:9mm;border-left-width:1mm;border-top-width:1mm}
.cb-tr{right:9mm;top:9mm;border-right-width:1mm;border-top-width:1mm}
.cb-bl{left:9mm;bottom:9mm;border-left-width:1mm;border-bottom-width:1mm}
.cb-br{right:9mm;bottom:9mm;border-right-width:1mm;border-bottom-width:1mm}

.mk{position:absolute;font-size:24pt;font-weight:800;line-height:1;text-align:center}
.mk .shp{display:block;font-size:16pt;line-height:1.2;margin-top:0.5mm}
.mk-tl{left:24mm;top:20mm}
.mk-tr{right:10mm;top:20mm}
.mk-bl{left:24mm;bottom:34mm}
.mk-br{right:10mm;bottom:34mm}

/* 双面说明 */
.dm{position:absolute;font-size:8pt;color:#333}
.dm b{color:#000}
.dm-tl{left:24mm;top:8mm}
.dm-tc{left:50%;top:8mm;transform:translateX(-50%)}
.dm-bl{left:40mm;bottom:24mm}
.dm-br{right:24mm;bottom:23mm}
.db{font-weight:800;font-size:9pt;border:0.6mm solid #000;border-radius:1mm;
    padding:1mm 2mm;text-align:center;line-height:1.25;font-style:normal}

/* 送纸边 */
.bar{position:absolute;left:50%;transform:translateX(-50%);bottom:14mm;
     width:60mm;height:2.2mm;background:#000;border-radius:0.8mm}
"""


def _sheet_page(n, total):
    """测试卡第 n 面（黑白、定位标记齐全）。"""
    side = "正" if n % 2 == 1 else "反"
    stack = "小号在上" if n % 2 == 1 else "大号在上"
    batch = "第一批（奇数页）" if n % 2 == 1 else "第二批（偶数页）"
    partner = n + 1 if n % 2 == 1 else n - 1
    return (
        "<div class='page'>"
        "<div class='cb cb-tl'></div><div class='cb cb-tr'></div>"
        "<div class='cb cb-bl'></div><div class='cb cb-br'></div>"
        "<div class='dm dm-tl'>此面 <b>%s</b> · 第 %d 面 / 共 %d 面</div>"
        "<div class='dm dm-tc'>叠放：<b>%s</b></div>"
        "<div class='subj'>数学</div>"
        "<div class='head'><b>数学 · 提醒卡</b><span>第 %d 面 / 共 %d 面 · %s</span></div>"
        "<div class='bind'></div><div class='bindt'>装订边 20mm</div>"
        "<div class='mk mk-tl'>1<span class=\"shp\">■</span></div>"
        "<div class='mk mk-tr'>2<span class=\"shp\">●</span></div>"
        "<div class='mk mk-bl'>3<span class=\"shp\">▲</span></div>"
        "<div class='mk mk-br'>4<span class=\"shp\">◆</span></div>"
        "<div class='box'>"
        "<div class='qno'>数学-00%d</div>"
        "<div class='t'>题目内容</div>"
        "<div class='s'>这是第 %d 面（%s）<br>"
        "这一面的背面应该是第 %d 面<br>"
        "四角 1■ 2● 3▲ 4◆ 位置对得上 = 方向正确</div>"
        "</div>"
        "<div class='foot'>第 %d 面 / 共 %d 面 · 总第 %d 面</div>"
        "<div class='dm dm-bl'>长边翻面</div>"
        "<div class='dm dm-br db'>↓ 头朝下<br>这一边先送</div>"
        "<div class='bar'></div>"
        "</div>"
        % (side, n, total, stack, n, total, batch,
           min(9, max(1, n)), n, ("正面" if n % 2 == 1 else "背面"), partner, n, total, n)
    )


def _test_card_html(n_pages):
    head = ("<!doctype html><html><head><meta charset=utf-8><style>"
            + _TEST_CARD_CSS + "</style></head><body>")
    body = "".join(_sheet_page(i, n_pages) for i in range(1, n_pages + 1))
    return head + body + "</body></html>"


def _mini_pdf(q):
    parity = (q.get("duplex") or [""])[0] or None
    try:
        n_pages = int((q.get("pages") or ["6"])[0])
    except BaseException:
        n_pages = 6
    n_pages = max(2, min(24, n_pages))
    html = _mini_html(n_pages)
    if parity in ("odd", "even"):
        parts = html.split("<div class='page'")[1:]
        if parity == "odd":
            keep = [p for i, p in enumerate(parts, 1) if i % 2 == 1]
        else:
            keep = [p for i, p in enumerate(parts, 1) if i % 2 == 0]
            keep = list(reversed(keep))
        html = html.split("<div class='page'")[0] + "".join("<div class='page'" + p for p in keep) + "</body></html>"
    tmp = os.path.join(HERE, "_mini_%d.pdf" % int(time.time() * 1000))
    wb.html_to_pdf(html, tmp)
    with open(tmp, "rb") as f:
        data = f.read()
    try:
        os.remove(tmp)
    except BaseException:
        pass
    return data


def _test_pdf(q):
    parity = (q.get("duplex") or [""])[0] or None
    try:
        n_pages = int((q.get("pages") or ["6"])[0])
    except BaseException:
        n_pages = 6
    n_pages = max(2, min(24, n_pages))

    html = _test_card_html(n_pages)
    if parity == "odd":
        parts = html.split("<div class='page'")[1:]
        keep = [p for i, p in enumerate(parts, 1) if i % 2 == 1]
        html = html.split("<div class='page'")[0] + "".join("<div class='page'" + p for p in keep) + "</body></html>"
    elif parity == "even":
        parts = html.split("<div class='page'")[1:]
        keep = [p for i, p in enumerate(parts, 1) if i % 2 == 0]
        keep = list(reversed(keep))
        html = html.split("<div class='page'")[0] + "".join("<div class='page'" + p for p in keep) + "</body></html>"

    tmp = os.path.join(HERE, "_test_%d.pdf" % int(time.time() * 1000))
    wb.html_to_pdf(html, tmp)
    with open(tmp, "rb") as f:
        data = f.read()
    try:
        os.remove(tmp)
    except BaseException:
        pass
    return data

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
    ids_s = g("ids", "")
    if ids_s:
        wanted = [x for x in ids_s.split(",") if x]
        byid = {_key(e): e for e in rows}
        rows = [byid[i] for i in wanted if i in byid]
        for e in rows:
            e["_eid"] = _key(e)
            if not e.get("code"):
                e["code"] = _make_code(e.get("subject"), e.get("no") or 0)
        return rows, mode, per_page, bind, subject
    if subject and subject != "全部":
        rows = [e for e in rows if (e.get("subject") or "") == subject]
    if only_unprinted:
        rows = [e for e in rows if not e.get("printed")]
    rows.sort(key=lambda e: e.get("timestamp") or 0)
    for e in rows:
        e["_eid"] = _key(e)
        if not e.get("code"):
            e["code"] = _make_code(e.get("subject"), e.get("no") or 0)
    return rows, mode, per_page, bind, subject


def _html(q):
    if (q.get("blank") or [""])[0] == "1":
        return BLANK_PAGE
    rows, mode, per_page, bind, subject = _opts(q)
    _attach_img_urls(rows)
    lay = wb.Layout(bind_mm=bind, mode=mode, per_page=per_page)
    name = {"remind": "提醒卡", "answer": "答案版", "question": "题目版"}.get(mode, "提醒卡")
    inter = q.get("interactive", ["0"])[0] == "1"
    parity = (q.get("duplex") or [""])[0] or None
    even_rev = (q.get("even_reverse") or ["1"])[0] == "1"
    pgc = (q.get("page_code") or [""])[0] or None
    return wb.build_html(rows, "错题卡", mode, per_page, lay, "%s · %s" % (subject, name),
                         inter, parity, even_rev, page_code=pgc)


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
    tmp = p + ".%d.tmp" % threading.get_ident()
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, p)


def _note_payload():
    out = []
    for n in _notes():
        out.append({
            "id": str(n.get("event_id") or ("n-%s" % (n.get("timestamp") or 0))),
            "subject": n.get("subject") or "",
            "content": n.get("content") or "",
            "tags": n.get("tags") or [],
            "time": n.get("time") or "",
        })
    return {"notes": out, "total": len(out)}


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




# ---------- 双面打印进度记忆 ----------
_PRINT_STATE = os.path.join(DATA_DIR, "print_state.json")
_PENDING_EVEN = os.path.join(HERE, "_pending_even.html")


def _load_pstate():
    try:
        with io.open(_PRINT_STATE, encoding="utf-8") as f:
            return json.load(f)
    except BaseException:
        return {}


def _save_pstate(st):
    try:
        tmp = _PRINT_STATE + ".tmp"
        with io.open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(st, ensure_ascii=False, indent=1))
        os.replace(tmp, _PRINT_STATE)
    except BaseException:
        pass


def _split_pages(html):
    """把整份 HTML 拆成 页头 + 页列表。"""
    head, *parts = html.split("<div class='page'")
    return head, ["<div class='page'" + p for p in parts]


def _pages_html(head, pages):
    body = "".join(pages)
    return head + body + ("" if body.rstrip().endswith("</html>") else "</body></html>")

_PRINTING = {"busy": False, "since": 0.0}
_LAST_PRINT = {"hash": "", "ts": 0.0}


def _printing():
    return bool(_PRINTING.get("busy"))


def _set_printing(v):
    _PRINTING["busy"] = bool(v)
    _PRINTING["since"] = time.time()



def _rows_by_parity(q2, rows):
    """按 build_html 的分组/分页逻辑，算每题落在奇数页还是偶数页。"""
    try:
        mode = (q2.get("mode") or ["answer"])[0]
        per_page = int((q2.get("per_page") or ["0"])[0] or 0)
        bind = float((q2.get("bind") or ["20"])[0] or 20)
    except BaseException:
        return rows, []
    lay = wb.Layout(bind_mm=bind, mode=mode, per_page=per_page)
    groups, seen = [], {}
    for e in rows:
        subj = (e.get("subject") or "未分类").strip() or "未分类"
        if subj not in seen:
            seen[subj] = []
            groups.append((subj, seen[subj]))
        seen[subj].append(e)
    all_pages = []
    for subj, grp in groups:
        for blocks in lay.pack(grp):
            all_pages.append([b["e"] for b in blocks])
    odd, even = [], []
    for i, pg in enumerate(all_pages):
        (odd if i % 2 == 0 else even).extend(pg)
    return odd, even


# ---------- 页面制打印（一页 = A4 一面） ----------
PAGE_LETTERS = {"数学": "A", "语文": "B", "英语": "C", "物理": "D", "化学": "E",
                "生物": "F", "政治": "G", "历史": "H", "地理": "I"}
_PAGES_DIR = os.path.join(DATA_DIR, "pages")
_PAGES_FILE = os.path.join(DATA_DIR, "pages.jsonl")
_DRAFT_FILE = os.path.join(DATA_DIR, "page_draft.json")


def _page_letter(subject):
    s = (subject or "未分类").strip()
    if s in PAGE_LETTERS:
        return PAGE_LETTERS[s]
    used = set(PAGE_LETTERS.values())
    try:
        for p in _load_pages():
            if p.get("letter"):
                used.add(p.get("letter"))
    except BaseException:
        pass
    for ch in "JKLMNOPQRSTUVWXYZ":
        if ch not in used:
            return ch
    return "Z"


def _load_pages():
    out = []
    if os.path.exists(_PAGES_FILE):
        with io.open(_PAGES_FILE, encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except BaseException:
                    pass
    return out


def _save_pages(pages):
    tmp = _PAGES_FILE + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as f:
        for p in pages:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    os.replace(tmp, _PAGES_FILE)


def _next_page_no(subject):
    letter = _page_letter(subject)
    used = [int(p.get("no") or 0) for p in _load_pages() if p.get("letter") == letter]
    return (max(used) + 1) if used else 1


def _page_code_of(subject, no):
    return "%s%02d" % (_page_letter(subject), no)


def _load_draft():
    try:
        with io.open(_DRAFT_FILE, encoding="utf-8") as f:
            return json.load(f)
    except BaseException:
        return {}


def _save_draft(d):
    try:
        tmp = _DRAFT_FILE + ".tmp"
        with io.open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(d, ensure_ascii=False))
        os.replace(tmp, _DRAFT_FILE)
    except BaseException:
        pass


def _draft_rows(d):
    ids = d.get("ids") or []
    byid = {_key(e): e for e in _errs()}
    rows = [byid[i] for i in ids if i in byid]
    for e in rows:
        e["_eid"] = _key(e)
        if not e.get("code"):
            e["code"] = _make_code(e.get("subject"), e.get("no") or 0)
    return rows


def _draft_ensure_code(d):
    subj = d.get("subject") or ""
    if subj and not d.get("code"):
        no = _next_page_no(subj)
        d["no"] = no
        d["code"] = _page_code_of(subj, no)
    return d


def _draft_payload(d):
    rows = _draft_rows(d)
    d = _draft_ensure_code(d)
    return {
        "ok": True,
        "subject": d.get("subject") or "",
        "code": d.get("code") or "",
        "ids": [_key(e) for e in rows],
        "count": len(rows),
        "rows": [{"id": _key(e), "code": e.get("code") or "", "subject": e.get("subject") or "",
                  "title": (e.get("original") or e.get("title") or "")[:60]} for e in rows],
    }


def _page_record(code):
    for p in _load_pages():
        if p.get("code") == code:
            return p
    return None


BLANK_PAGE = """<!doctype html><html><head><meta charset='utf-8'><style>
@page{size:A4;margin:0}*{box-sizing:border-box}
html,body{margin:0;background:#e8ebf1;padding:10mm 0 14mm}
.page{width:210mm;height:297mm;position:relative;overflow:hidden;outline:.5mm solid #7f8794;
  margin:0 auto 12mm;background:#fff;box-shadow:0 1.5mm 6mm rgba(0,0,0,.18)}
.ph{position:absolute;left:20mm;right:10mm;top:18mm;bottom:18mm;border:0.5mm dashed #c2c8d2;
  border-radius:3mm;display:flex;flex-direction:column;align-items:center;justify-content:center;
  gap:5mm;color:#9aa3b3;font-family:"Microsoft YaHei",sans-serif}
.ph .a{font-size:18pt;font-weight:700;color:#8a93a3}
.ph .b{font-size:11pt}
</style></head><body>
<div class='page'><div class='ph'><div class='a'>空白页</div>
<div class='b'>从左侧点选错题，加入本页</div>
<div class='b' style='font-size:9pt'>A4 · 210 × 297 mm · 单面</div></div></div>
</body></html>"""

# ---------- 直接打印 ----------
def _find_edge():
    for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if os.path.exists(p):
            return p
    return None


def _doc_html(q, page_code=None):
    """和 PDF 导出完全同一套排版，返回 HTML。"""
    rows, mode, per_page, bind, subject = _opts(q)
    _attach_img_urls(rows)
    lay = wb.Layout(bind_mm=bind, mode=mode, per_page=per_page)
    name = {"remind": "提醒卡", "answer": "答案版", "question": "题目版"}.get(mode, "提醒卡")
    parity = (q.get("duplex") or [""])[0] or None
    even_rev = (q.get("even_reverse") or ["1"])[0] == "1"
    html = wb.build_html(rows, "错题卡", mode, per_page, lay, "%s · %s" % (subject, name),
                         False, parity, even_rev, page_code=page_code)
    return html, rows


def _html_to_pngs(html, tag="p"):
    """把 HTML 的每一页截成 A4 图片，返回 (png列表, 临时目录)。"""
    import subprocess
    edge = _find_edge()
    if not edge:
        raise RuntimeError("找不到 Edge 浏览器")
    ts = int(time.time() * 1000)
    tmpd = os.path.join(HERE, "_p%dk_%d" % (time.time_ns() % 10000, ts % 100000))
    os.makedirs(tmpd, exist_ok=True)
    head, *parts = html.split("<div class='page'")
    pngs = []
    for i, part in enumerate(parts, 1):
        doc = head + "<div class='page'" + part
        if not doc.rstrip().endswith("</html>"):
            doc += "</body></html>"
        fp = os.path.join(tmpd, "p%02d.html" % i)
        png = os.path.join(tmpd, "p%02d.png" % i)
        with open(fp, "w", encoding="utf-8") as f:
            f.write(doc)
        ok = False
        for attempt in range(3):
            try:
                if os.path.exists(png):
                    os.remove(png)
            except BaseException:
                pass
            try:
                subprocess.run(
                    [edge, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                     "--user-data-dir=" + os.path.join(tmpd, "ud%d_%d" % (i, attempt)),
                     "--force-device-scale-factor=3",
                     "--window-size=794,1123",
                     "--virtual-time-budget=9000",
                     "--screenshot=" + png,
                     "file:///" + fp.replace("\\", "/")],
                    timeout=120, creationflags=0x08000000,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except BaseException:
                pass
            try:
                if os.path.exists(png) and os.path.getsize(png) > 5000:
                    ok = True
                    break
            except BaseException:
                pass
            time.sleep(1.0)
        if ok:
            pngs.append(png)
        else:
            raise RuntimeError("第 %d 页渲染失败（重试 3 次仍空白）" % i)
    time.sleep(0.4)
    return pngs, tmpd


def _print_pngs(pngs, printer):
    if printer == "__test__":          # 自检用：不真的打纸
        return len(pngs)
    import subprocess
    ps = os.path.join(HERE, "_print_pngs.ps1")
    if not os.path.exists(ps):
        raise RuntimeError("缺少 _print_pngs.ps1")
    cmd = ["powershell", "-ExecutionPolicy", "Bypass", "-File", ps,
           "-Printer", printer] + list(pngs)
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300,
                       creationflags=0x08000000)
    out = (r.stdout or "").strip()
    if not out.startswith("OK"):
        raise RuntimeError((out + " " + (r.stderr or ""))[:300] or "打印失败")
    try:
        got = int(out.split()[1])
    except BaseException:
        got = len(pngs)
    if got != len(pngs):
        raise RuntimeError("打印机只接受了 %d / %d 页，已中止（请重试）" % (got, len(pngs)))
    return got


def _list_printers():
    import subprocess
    ps = ("Get-CimInstance Win32_Printer | Where-Object { -not $_.WorkOffline } | "
          "ForEach-Object { $_.Name + '|' + [int]$_.Default + '|' + [int]$_.PrinterStatus }")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, text=True, timeout=30,
                           creationflags=0x08000000)
        out = []
        for line in (r.stdout or "").splitlines():
            line = line.strip()
            if not line or "|" not in line:
                continue
            parts = line.rsplit("|", 2)
            if len(parts) != 3:
                continue
            out.append({"name": parts[0], "default": parts[1] == "1",
                        "status": int(parts[2] or 0)})
        return out
    except BaseException:
        return []

def _pdf(q):
    rows, mode, per_page, bind, subject = _opts(q)
    _attach_img_urls(rows)
    lay = wb.Layout(bind_mm=bind, mode=mode, per_page=per_page)
    name = {"remind": "提醒卡", "answer": "答案版", "question": "题目版"}.get(mode, "提醒卡")
    parity = (q.get("duplex") or [""])[0] or None
    even_rev = (q.get("even_reverse") or ["1"])[0] == "1"
    html = wb.build_html(rows, "错题卡", mode, per_page, lay, "%s · %s" % (subject, name),
                         False, parity, even_rev)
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



# ---------- AI 识别（DeepSeek V4.1 Flash，支持图片） ----------
AI_CFG_PATH = os.path.join(DATA_DIR, "pc_ai.json") if DATA_DIR else ""

_AI_DEFAULT = {
    # 密钥绝不写进源码。只从环境变量 DEEPSEEK_API_KEY 或本机
    # data/pc_ai.json（已被 .gitignore 忽略）读取。
    "api_key": "",
    "base_url": "https://api.deepseek.com",
    "model": "deepseek-flash",
    "effort": "high",
}


def _ai_cfg():
    cfg = dict(_AI_DEFAULT)
    try:
        p = os.path.join(DATA_DIR, "pc_ai.json")
        if os.path.exists(p):
            with io.open(p, encoding="utf-8-sig") as f:
                cfg.update(json.loads(f.read() or "{}"))
    except BaseException:
        pass
    env_key = (os.environ.get("DEEPSEEK_API_KEY") or "").strip()
    if env_key:
        cfg["api_key"] = env_key
    # 只允许把密钥发送给 DeepSeek 官方 HTTPS 接口，防止本地配置被篡改后泄露密钥。
    base_url = str(cfg.get("base_url") or "").strip().rstrip("/")
    try:
        parsed = urllib.parse.urlsplit(base_url)
        if parsed.scheme != "https" or parsed.hostname != "api.deepseek.com":
            base_url = _AI_DEFAULT["base_url"]
    except BaseException:
        base_url = _AI_DEFAULT["base_url"]
    cfg["base_url"] = base_url
    return cfg


def _ai_save_cfg(cfg):
    try:
        p = os.path.join(DATA_DIR, "pc_ai.json")
        os.makedirs(DATA_DIR, exist_ok=True)
        with io.open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(cfg, ensure_ascii=False, indent=2))
    except BaseException:
        pass


def _ai_public_cfg():
    """给网页/局域网的配置视图：只透露是否已配置，绝不返回密钥的任何片段。"""
    cfg = _ai_cfg()
    cfg["has_api_key"] = bool((cfg.get("api_key") or "").strip())
    cfg["api_key"] = ""
    return cfg


def _data_uri(fn):
    try:
        import base64
        from PIL import Image
        p = os.path.join(_img_dir(), fn)
        im = Image.open(p).convert("RGB")
        w, h = im.size
        if w > 1400:
            im = im.resize((1400, int(h * 1400.0 / w)), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except BaseException:
        return ""


def _sanitize_svg(svg):
    """去掉脚本/事件属性，只留纯 SVG 图形。"""
    try:
        import re as _re
        svg = str(svg or "").strip()
        svg = _re.sub(r"(?is)<script[^>]*>.*?</script>", "", svg)
        svg = _re.sub(r"(?is)<foreignObject[^>]*>.*?</foreignObject>", "", svg)
        svg = _re.sub(r"(?is)<\s*(style|iframe|object|embed)\b[^>]*>.*?</\s*\1\s*>", "", svg)
        svg = _re.sub(r"(?is)<\s*/?\s*(style|iframe|object|embed)\b[^>]*>", "", svg)
        svg = _re.sub(r"(?i)\son[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*')", "", svg)
        svg = _re.sub(r"(?i)\s(?:xlink:)?href\s*=\s*(\"[^\"]*\"|'[^']*')", "", svg)
        return svg.strip()
    except BaseException:
        return ""


def _ai_ocr(fn, subject_hint=""):
    """识别一张错题照片：返回 {"subject","original","figs","ok","error"}
    figs: [{title, svg}] —— 题目里的示意图由 AI 重绘成干净的黑白 SVG（可打印）。"""
    cfg = _ai_cfg()
    key = (cfg.get("api_key") or "").strip()
    if not key:
        return {"ok": False, "error": "没配置 API Key"}
    uri = _data_uri(fn)
    if not uri:
        return {"ok": False, "error": "图片读不到"}
    prompt = (
        "你是错题整理助手。图里是一道中学题的拍照，可能带草稿、笔迹、空白答题框。\n"
        "请做三件事：\n"
        "1) 只抄出**正式题目文字**，忽略草稿/涂改/手写计算/答题空白；公式用普通字符和 Unicode（如 x²、√3、≤），不要 LaTeX；"
        "被草稿遮住看不清的字按题意推断，实在不确定就照上下文补。\n"
        "2) 判断学科（数学/物理/化学/英语/生物/语文/其他）。\n"
        "3) 看题目里有没有**配图 / 示意图 / 坐标图**。有的话，把每一张图**重画成干净的黑白 SVG**（像教科书插图）：\n"
        "   - 只画图本身，不要画题目文字；白底黑线\n"
        "   - 只用 line / path / text / polygon / circle / rect；线宽 3~4，字号 18~24，黑色\n"
        "   - 忠实表达几何关系与标注（θ、F、m、t/s、F/N、2√3mg、8、O 等）\n"
        "   - 每张图单独一个 <svg viewBox=\"0 0 420 320\" xmlns=\"http://www.w3.org/2000/svg\">…</svg>\n"
        "   - 如果只是没用的图 / 没有图，figs 就给 []\n"
        "只输出 JSON，不要解释、不要 markdown 代码块：\n"
        "{\"subject\":\"物理\",\"original\":\"题干原文\",\"figs\":[{\"title\":\"图1\",\"svg\":\"<svg ...>...</svg>\"}]}"
    )
    if subject_hint:
        prompt += "\n提示：用户已选学科为「%s」，可以纠正。" % subject_hint
    payload = {
        "model": cfg.get("model") or "deepseek-flash",
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": uri}},
                {"type": "text", "text": prompt},
            ],
        }],
        "max_tokens": 12000,
    }
    try:
        req = urllib.request.Request(
            (cfg.get("base_url") or "https://api.deepseek.com").rstrip("/") + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=300) as r:
            data = json.loads(r.read().decode("utf-8"))
        content = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
        mt = None
        import re as _re
        m = _re.search(r"\{[\s\S]*\}", content)
        if m:
            try:
                mt = json.loads(m.group(0))
            except BaseException:
                mt = None
        if not mt:
            return {"ok": False, "error": "AI 没返回可解析的 JSON", "raw": content[:300]}
        subj = (mt.get("subject") or "").strip()
        orig = (mt.get("original") or "").strip()
        figs = []
        for fg in (mt.get("figs") or []):
            if isinstance(fg, dict):
                svg = _sanitize_svg(fg.get("svg") or "")
                title = str(fg.get("title") or "").strip()
            else:
                svg = _sanitize_svg(fg)
                title = ""
            if svg and "<svg" in svg:
                figs.append({"title": title, "svg": svg})
        return {"ok": True, "subject": subj, "original": orig, "figs": figs}
    except Exception as ex:
        return {"ok": False, "error": str(ex)[:200]}

# ---------- 手机上传页面 ----------
PHONE_HTML = """<!doctype html><html lang=zh><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<meta name="theme-color" content="#0F1017">
<link rel="manifest" href="/phone/manifest.json">
<link rel="icon" href="/phone/icon.png">
<title>池鱼拍照</title>
<style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{overflow-x:hidden;background:#0F1017}
body{margin:0;color:#E8EBF5;font:16px/1.6 -apple-system,"Microsoft YaHei",sans-serif;
  min-height:100vh;display:flex;flex-direction:column}
.bar{display:flex;align-items:center;gap:8px;padding:10px 14px;width:100%;overflow:hidden}
.bar h1{font-size:17px;margin:0;flex:1}
.dot{width:8px;height:8px;border-radius:50%;background:#EF5350}
.dot.on{background:#9ECE6A}
#st{font-size:12px;color:#8B93A7;white-space:nowrap}
.subs{display:flex;gap:8px;padding:0 14px 10px;overflow-x:auto}
.sub{padding:7px 14px;border-radius:999px;background:#1A1D28;border:1px solid #262A3A;
  color:#9AA3B8;font-size:14px;white-space:nowrap;cursor:pointer}
.sub.on{background:#1781FF;border-color:#1781FF;color:#fff;font-weight:700}
#stage{position:relative;flex:1;min-height:52vh;background:#000}
video{width:100%;height:100%;object-fit:cover;display:block}
#shot{display:none;width:100%;height:100%;object-fit:contain;background:#000}
.bottom{display:flex;align-items:center;justify-content:space-between;padding:14px 22px 26px}
.side{width:64px;height:64px;border-radius:14px;background:#1A1D28;border:1px solid #2A3040;
  display:flex;align-items:center;justify-content:center;font-size:14px;color:#C9D2E6;cursor:pointer}
.shutter{width:78px;height:78px;border-radius:50%;background:#fff;border:5px solid #999;
  cursor:pointer}
.shutter:active{transform:scale(.96)}
.confirm{display:none;gap:14px;align-items:center;justify-content:center;padding:14px 22px 26px}
.cbtn{flex:1;height:60px;border-radius:16px;display:flex;align-items:center;justify-content:center;
  font-size:19px;font-weight:700;border:0;font-family:inherit;cursor:pointer}
.retake{background:#1D2030;color:#C9D2E6;border:1px solid #2A3040}
.save{background:#50C878;color:#06301a}
#log{font-size:13px;color:#8B93A7;padding:0 14px 10px;min-height:20px}
</style></head><body>
<div class=bar><span class=dot id=dot></span><h1>池鱼拍照</h1><span id=st>连接中…</span></div>
<div class=subs id=subs></div>
<div id=stage>
  <video id=live playsinline autoplay muted></video>
  <img id=shot>
</div>
<div id=log></div>
<div class=bottom id=bottomBar>
  <div class=side id=gal>相册</div>
  <div class=shutter id=shutter></div>
  <div class=side style="visibility:hidden"></div>
</div>
<div class=confirm id=confirmBar>
  <button class="cbtn retake" id=retake>✗ 重拍</button>
  <button class="cbtn save" id=save>✓ 保存上传</button>
</div>
<input id=f1 type=file accept="image/*" capture=environment hidden>
<input id=f2 type="file" accept="image/*" multiple hidden>
<script>
var SUBS = ['数学','物理','化学','英语','生物','语文','其他'];
var subject = localStorage.getItem('q_subject') || '数学';
var shotBlob = null;
var st = document.getElementById('st'), dot = document.getElementById('dot'), log = document.getElementById('log');
var video = document.getElementById('live'), shot = document.getElementById('shot');
var stage = document.getElementById('stage');

function renderSubs() {
  document.getElementById('subs').innerHTML = SUBS.map(function(s){
    return '<div class="sub ' + (s === subject ? 'on' : '') + '" data-s="' + s + '">' + s + '</div>';
  }).join('');
  document.querySelectorAll('.sub').forEach(function(el){
    el.onclick = function(){
      subject = el.dataset.s;
      localStorage.setItem('q_subject', subject);
      renderSubs();
    };
  });
}
renderSubs();

fetch('/api/state', {cache:'no-store'}).then(function(r){return r.json()}).then(function(j){
  dot.className = 'dot on';
  st.textContent = '已连接';
}).catch(function(){ dot.className='dot'; st.textContent='没连上电脑'; });

function showShot(blob) {
  shotBlob = blob;
  shot.src = URL.createObjectURL(blob);
  shot.style.display = 'block';
  video.style.display = 'none';
  document.getElementById('bottomBar').style.display = 'none';
  document.getElementById('confirmBar').style.display = 'flex';
}
function backToLive() {
  shotBlob = null;
  shot.style.display = 'none';
  video.style.display = 'block';
  document.getElementById('bottomBar').style.display = 'flex';
  document.getElementById('confirmBar').style.display = 'none';
}

document.getElementById('shutter').onclick = function(){
  if (!video.videoWidth) { document.getElementById('f1').click(); return; }
  var c = document.createElement('canvas');
  c.width = video.videoWidth; c.height = video.videoHeight;
  c.getContext('2d').drawImage(video, 0, 0, c.width, c.height);
  c.toBlob(function(b){ showShot(b); }, 'image/jpeg', 0.9);
};
document.getElementById('retake').onclick = backToLive;

document.getElementById('save').onclick = async function(){
  if (!shotBlob) return;
  log.textContent = '⏳ 正在上传…';
  try {
    var r = await fetch('/api/upload?name=shot_' + Date.now() + '.jpg&auto=1&subject=' + encodeURIComponent(subject),
                        {method:'POST', body: shotBlob});
    var j = await r.json();
    if (j.ok) {
      log.textContent = '✅ 已保存：' + (j.code || '') + '（电脑上能看到）';
      try { navigator.vibrate && navigator.vibrate(50); } catch(e) {}
      backToLive();
    } else { log.textContent = '❌ 上传失败'; }
  } catch (e) { log.textContent = '❌ 连不上电脑：' + e; }
};

document.getElementById('gal').onclick = function(){ document.getElementById('f2').click(); };

document.getElementById('f1').onchange = function(){
  if (!this.files || !this.files.length) return;
  var f = this.files[0]; this.value = '';
  sendFile(f);
};
document.getElementById('f2').onchange = function(){
  var fs = this.files || []; this.value = '';
  for (var i = 0; i < fs.length; i++) sendFile(fs[i]);
};
async function sendFile(f) {
  log.textContent = '⏳ 正在上传…';
  try {
    var r = await fetch('/api/upload?name=' + encodeURIComponent(f.name) + '&auto=1&subject=' + encodeURIComponent(subject),
                        {method:'POST', body:f});
    var j = await r.json();
    if (j.ok) { log.textContent = '✅ 已保存：' + (j.code||'') + '（电脑上能看到）'; }
    else { log.textContent = '❌ 上传失败'; }
  } catch(e) { log.textContent = '❌ 连不上电脑：' + e; }
}

// 尝试实时相机
(async function(){
  try {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw 0;
    var stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: { ideal: 'environment' }, width: { ideal: 1440 } }, audio: false
    });
    video.srcObject = stream;
    await video.play();
  } catch(e) {
    st.textContent = '用系统相机';
  }
})();
</script></body></html>"""


MOBILE_LAYOUT_HTML = r"""<!doctype html><html lang=zh><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1,maximum-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#0F1017">
<title>池鱼错题 · 手机排版</title>
<style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;background:#0F1017;color:#E8EBF5;font:15px/1.6 -apple-system,"Microsoft YaHei",sans-serif;padding:0 12px 110px}
.hd{position:sticky;top:0;background:rgba(15,16,23,.96);z-index:5;padding:10px 0 8px;backdrop-filter:blur(8px);border-bottom:1px solid #1C2030}
.top{display:flex;align-items:center;justify-content:space-between;gap:8px}
.top h1{font-size:19px;margin:0}
.pill{display:inline-block;font-size:11px;font-weight:600;border-radius:999px;padding:3px 9px;border:1px solid #3A4159;color:#C9D1E4;white-space:nowrap}
.pill.draft{color:#FFD08A;border-color:#5A4620;background:rgba(255,183,77,.10)}
.code{color:#FF9E96;font-weight:700}
.sum{font-size:12.5px;color:#A7AFC2;margin-top:4px}
.pv{position:relative;width:100%;background:#fff;border-radius:12px;overflow:hidden;border:1px solid #262A3A;aspect-ratio:210/297;margin-top:10px}
.pv img{width:100%;height:100%;object-fit:contain;display:block;background:#fff}
.pv .ph{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;color:#666;font-size:13px}
.pv .tap{position:absolute;right:8px;bottom:8px;font-size:11px;color:#111}
.pv .tap span{background:rgba(255,255,255,.9);border:1px solid #bbb;border-radius:999px;padding:3px 10px}
.actions{display:flex;gap:8px;margin-top:10px}
.btn{flex:1;min-height:46px;border-radius:12px;border:1px solid #262A3A;background:#1A1D28;color:#E8EBF5;font-size:14.5px;font-family:inherit;font-weight:600;cursor:pointer}
.btn.primary{background:#5B8DEF;border:0;color:#08101F}
.btn:disabled{opacity:.4}
.btn:active{filter:brightness(1.1)}
.sec{margin-top:18px}
.sec h2{font-size:13px;color:#C2C9DA;margin:0 0 6px;display:flex;gap:6px;align-items:center;font-weight:600}
.cnt{background:#222739;border-radius:999px;padding:0 7px;font-size:11px;color:#C9D1E4;font-weight:600}
input{width:100%;min-height:44px;background:#12141D;border:1px solid #262A3A;color:#E8EBF5;border-radius:10px;padding:9px 12px;font-size:15px;font-family:inherit}
input::placeholder{color:#7C8598}
input:focus{outline:2px solid rgba(122,162,247,.5);outline-offset:1px;border-color:#7AA2F7}
.chips{display:flex;gap:6px;overflow-x:auto;padding:6px 0 8px}
.chip{flex:0 0 auto;min-height:36px;padding:0 13px;border-radius:999px;border:1px solid #262A3A;background:#12141D;color:#C9D1E4;font-size:13px;font-family:inherit;cursor:pointer}
.chip.on{background:rgba(122,162,247,.18);border-color:#7AA2F7;color:#fff;font-weight:600}
.card{background:#171926;border:1px solid #262A3A;border-radius:12px;padding:10px 12px;margin-bottom:8px}
.card .r{display:flex;justify-content:space-between;align-items:center;gap:8px}
.card .c{color:#FF9E96;font-weight:700;font-size:12px}
.card .t{color:#C9D1E4;font-size:13.5px;margin-top:2px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.card .sub{font-size:11px;color:#8B93A7}
.card .ops{display:flex;gap:6px;margin-top:8px}
.op{min-height:38px;min-width:42px;padding:0 10px;border-radius:9px;border:1px solid #262A3A;background:#12141D;color:#C9D1E4;font-size:12.5px;font-family:inherit;cursor:pointer}
.op.add{border-color:#3B5A9A;color:#BBD0FF;flex:1;font-weight:600;min-height:40px}
.op:active{background:#1F2434}
.op:disabled{opacity:.35}
.empty{font-size:12.5px;color:#98A1B5;border:1px dashed #262A3A;border-radius:10px;padding:12px;background:#101320}
.bar{position:fixed;left:0;right:0;bottom:0;padding:8px 12px calc(8px + env(safe-area-inset-bottom));background:rgba(15,16,23,.96);border-top:1px solid #262A3A;display:flex;gap:8px;backdrop-filter:blur(8px);z-index:6}
.bar .btn{min-height:48px;font-size:14px}
.toast{position:fixed;left:50%;bottom:84px;transform:translate(-50%,8px);background:#1D2030;border:1px solid #2A3044;padding:10px 16px;border-radius:12px;font-size:13px;opacity:0;transition:.2s;pointer-events:none;z-index:99;max-width:88vw;text-align:center}
.toast.on{opacity:1;transform:translate(-50%,0)}
a{color:#BBD0FF}
</style></head><body>
<div class="hd">
  <div class="top"><h1>排版打印</h1><span class="pill" id="pill">空白页</span></div>
  <div class="sum" id="sum">正在加载…</div>
</div>
<div class="pv" id="pv" onclick="openBig()"><img id="pvimg" alt="A4 预览" src=""><div class="ph" id="pvph">生成预览中…</div><div class="tap"><span>点一下看大图</span></div></div>
<div class="actions">
  <button class="btn" id="clearBtn" onclick="clearDraft()">清空</button>
  <button class="btn primary" id="printBtn" onclick="printPage()">🖨 打印本页</button>
</div>
<div class="sec">
  <h2>本页题目 <span class="cnt" id="curCnt">0</span></h2>
  <div id="cur"></div>
</div>
<div class="sec">
  <h2>未归档错题 <span class="cnt" id="poolCnt">0</span></h2>
  <input id="q" placeholder="搜题干 / 错因 / 题号…" oninput="renderPool()">
  <div class="chips" id="chips"></div>
  <div id="pool"></div>
</div>
<div class="sec">
  <h2>页面存档</h2>
  <input id="pgq" placeholder="搜页码，如 A01" oninput="loadPages()">
  <div id="arch" style="margin-top:8px"></div>
</div>
<div class="bar">
  <button class="btn" onclick="location.href='/m'">错题本</button>
  <button class="btn" onclick="window.scrollTo({top:0,behavior:'smooth'})">回顶部</button>
</div>
<div class="toast" id="toast"></div>
<script>
var S={state:{errors:[]},draft:{ids:[],rows:[],count:0,code:''},pages:[],filter:'',busy:false};
function $(id){return document.getElementById(id)}
function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]})}
function toast(m,t){var e=$('toast');e.textContent=m;e.classList.add('on');clearTimeout(e._h);e._h=setTimeout(function(){e.classList.remove('on')},t||2400)}
async function jget(u){try{var r=await fetch(u,{cache:'no-store'});return await r.json()}catch(e){return {ok:false,error:String(e)}}}
async function jpost(u,b){try{var r=await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b||{})});return await r.json()}catch(e){return {ok:false,error:String(e)}}}
function pvUrl(){var d=S.draft;if(d&&d.ids&&d.ids.length){return '/preview?ids='+encodeURIComponent(d.ids.join(','))+'&page_code='+encodeURIComponent(d.code||'')+'&mode=answer&bind=20&per_page=0&interactive=0&v='+Date.now()}return '/preview?blank=1&v='+Date.now()}
function thumbUrl(){var d=S.draft;var ids=(d&&d.ids&&d.ids.length)?d.ids.join(','):'';return '/api/page/thumb?ids='+encodeURIComponent(ids)+'&page_code='+encodeURIComponent((d&&d.code)||'')+'&v='+Date.now()}
function openBig(){window.open(pvUrl(),'_blank')}
function setBusy(on){S.busy=!!on;var b=$('printBtn'),c=$('clearBtn'),empty=!(S.draft&&S.draft.count);if(b){b.disabled=S.busy||empty;b.textContent=S.busy?'正在打印…':'🖨 打印本页'}if(c)c.disabled=S.busy||empty}
function render(){
  var d=S.draft||{ids:[],rows:[],count:0};var has=!!(d.ids&&d.ids.length);
  $('pill').textContent=has?'草稿 · 未打印':'空白页';$('pill').className='pill'+(has?' draft':'');
  $('sum').innerHTML=has?('本页 <b>'+d.count+'</b> 题 · <span class="code">'+esc(d.subject||'')+' '+esc(d.code||'')+'</span>　打印后自动存档'):'本页还是空的 → 在下面「未归档错题」里点题加入';
  var im=$('pvimg'),ph=$('pvph');var tu=thumbUrl();if(im.getAttribute('data-u')!==tu){im.setAttribute('data-u',tu);ph.style.display='flex';im.onload=function(){ph.style.display='none'};im.onerror=function(){ph.textContent='预览生成失败，点一下看大图';ph.style.display='flex'};im.src=tu}
  renderCur();renderChips();renderPool();setBusy(false);
}
function renderCur(){
  var rows=(S.draft&&S.draft.rows)||[];
  $('curCnt').textContent=rows.length;
  if(!rows.length){$('cur').innerHTML='<div class="empty">还没有题。下面点「＋ 加入本页」。</div>';return}
  $('cur').innerHTML=rows.map(function(r,i){
    return '<div class="card"><div class="r"><span class="c">'+esc(r.code||'')+'</span><span class="sub">'+esc(r.subject||'')+'</span></div>'+
      '<div class="t">'+esc(r.title||'（未填题干）')+'</div>'+
      '<div class="ops">'+
      '<button class="op" '+(i===0?'disabled ':'')+'onclick="move(\''+r.id+'\',\'up\')" aria-label="上移">↑ 上移</button>'+
      '<button class="op" '+(i===rows.length-1?'disabled ':'')+'onclick="move(\''+r.id+'\',\'down\')" aria-label="下移">↓ 下移</button>'+
      '<button class="op" style="flex:1;border-color:#5A2A2A;color:#FFB4B4" onclick="removeQ(\''+r.id+'\')">× 移除</button>'+
      '</div></div>';
  }).join('');
}
function renderChips(){
  var subs=[];(S.state.errors||[]).forEach(function(e){if(!e.page_code&&e.subject&&subs.indexOf(e.subject)<0)subs.push(e.subject)});
  if(S.filter&&subs.indexOf(S.filter)<0)S.filter='';
  $('chips').innerHTML=[''].concat(subs).map(function(s){
    return '<button class="chip '+(S.filter===s?'on':'')+'" onclick="setFilter(\''+esc(s)+'\')">'+(s?esc(s):'全部')+'</button>'}).join('');
}
function setFilter(s){S.filter=s;renderChips();renderPool()}
function renderPool(){
  var kw=($('q').value||'').trim().toLowerCase();
  var cur={};(S.draft.ids||[]).forEach(function(i){cur[i]=1});
  var base=(S.state.errors||[]).filter(function(e){return !e.page_code&&!cur[e.id]});
  var list=base.filter(function(e){
    if(S.filter&&e.subject!==S.filter)return false;
    if(!kw)return true;
    var h=((e.code||'')+' '+(e.subject||'')+' '+(e.title||'')+' '+(e.mistake||'')+' '+(e.idea||'')+' '+(e.answer||'')).toLowerCase();
    return h.indexOf(kw)>=0;
  });
  $('poolCnt').textContent=base.length;
  if(!list.length){$('pool').innerHTML='<div class="empty">'+(base.length?'没搜到符合条件的题。':'没有未归档的题了——都归到页面存档里了。')+'</div>';return}
  $('pool').innerHTML=list.map(function(e){
    return '<div class="card"><div class="r"><span class="c">'+esc(e.code||'')+'</span><span class="sub">'+esc(e.subject||'')+'</span></div>'+
      '<div class="t">'+esc(e.title||'（未填题干）')+'</div>'+
      '<div class="ops"><button class="op add" onclick="addQ(\''+e.id+'\')">＋ 加入本页</button></div></div>';
  }).join('');
}
async function addQ(id){if(S.busy)return;var j=await jpost('/api/page/add',{id:id});if(!j.ok){toast(j.error||'加不进去');return}S.draft=j;render()}
async function removeQ(id){if(S.busy)return;var j=await jpost('/api/page/remove',{id:id});if(j.ok){S.draft=j;render()}}
async function move(id,dir){if(S.busy)return;var j=await jpost('/api/page/move',{id:id,dir:dir});if(j.ok){S.draft=j;render()}}
async function clearDraft(){if(S.busy||!(S.draft&&S.draft.count))return;if(!confirm('清空当前这页？'))return;var j=await jpost('/api/page/clear',{});S.draft=j;render();toast('已清空本页')}
async function printPage(){
  if(S.busy)return;if(!S.draft||!S.draft.count){toast('本页还是空的，先加题');return}
  if(!confirm('打印本页 '+(S.draft.code||'')+'？\n电脑会立刻打印这一页，打完自动存档。'))return;
  S.busy=true;setBusy(true);toast('正在发送到电脑打印，请稍候…',8000);
  var j=await jpost('/api/page/print',{printer:''});
  S.busy=false;
  if(j.ok){toast('已打印 '+j.code+'，已存档');await reload()}else{setBusy(false);toast('打印失败：'+(j.error||''),4000)}
}
async function loadPages(){
  var q=($('pgq').value||'').trim();var j=await jget('/api/pages?q='+encodeURIComponent(q));S.pages=(j.pages||[]);
  var el=$('arch');
  if(!S.pages.length){el.innerHTML='<div class="empty">'+(q?'没搜到这个页码。':'还没有打印存档的页面。')+'</div>';return}
  el.innerHTML=S.pages.map(function(p){
    return '<div class="card"><div class="r"><span class="c">'+esc(p.code)+'</span><span class="sub">'+esc(p.subject)+' · '+p.count+' 题</span></div>'+
      '<div class="sub" style="margin-top:3px">已打印 '+(p.printed||0)+' 次 · 最近 '+esc(p.last_printed||'—')+'</div>'+
      '<div class="ops"><a class="op" style="display:inline-flex;align-items:center;text-decoration:none" target="_blank" href="/page/'+encodeURIComponent(p.code)+'">查看</a>'+
      '<button class="op" onclick="reprint(\''+p.code+'\')">重打</button>'+
      '<button class="op" onclick="copyPage(\''+p.code+'\')">复制为新页</button></div></div>';
  }).join('');
}
async function reprint(code){if(S.busy)return;if(!confirm('重打 '+code+'？（按原样再打一次，打印次数 +1）'))return;S.busy=true;toast('正在重打 '+code+'…',6000);var j=await jpost('/api/page/reprint',{code:code,printer:''});S.busy=false;if(j.ok){toast('已重打 '+code);loadPages()}else toast('重打失败：'+(j.error||''),4000)}
async function copyPage(code){if(S.busy)return;var j=await jpost('/api/page/copy',{code:code});if(j.ok){S.draft=j;render();toast('已复制为新页：'+(j.code||''))}else toast(j.error||'复制失败')}
async function reload(){S.state=await jget('/api/state');S.draft=await jget('/api/page/current');render();loadPages()}
reload();
</script></body></html>
"""

VIEW_HTML = """<!doctype html><html lang=zh><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1,maximum-scale=1">
<meta name="theme-color" content="#0F1017">
<title>池鱼错题 · 手机查看</title>
<style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent;max-width:100%}
html,body{overflow-x:hidden;max-width:100%}
body{margin:0;background:#0F1017;color:#E8EBF5;font:15px/1.6 -apple-system,"Microsoft YaHei",sans-serif;padding:12px 12px 40px}
h1{font-size:19px;margin:4px 0 2px}
.sub{font-size:12px;color:#8B93A7;margin:0 0 12px}
.chips{display:flex;gap:8px;overflow-x:auto;padding-bottom:10px;margin-bottom:6px}
.chip{padding:6px 13px;border-radius:999px;background:#1A1D28;border:1px solid #262A3A;color:#9AA3B8;white-space:nowrap;font-size:13px}
.chip.on{background:#1781FF;border-color:#1781FF;color:#fff;font-weight:700}
.item{background:#171926;border:1px solid #262A3A;border-radius:14px;padding:12px;margin-bottom:10px;width:100%}
.item .top{display:flex;justify-content:space-between;align-items:center;font-size:12px;color:#8B93A7;margin-bottom:6px;gap:8px}
.item .top span{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.item .code{color:#FF8A80;font-weight:700;font-size:13px}
.item .q{font-size:15px;color:#E8EBF5;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.item .more{font-size:12px;color:#5B6478;margin-top:6px}
.badge{font-size:11px;padding:1px 8px;border-radius:999px;border:1px solid #3A4159;color:#9AA3B8}
.badge.ok{color:#9ECE6A;border-color:rgba(158,206,106,.5)}
.badge.bad{color:#FF8A80;border-color:rgba(239,83,80,.5)}
.badge.warn{color:#FFB74D;border-color:rgba(255,183,77,.5)}
#mask{position:fixed;inset:0;background:rgba(0,0,0,.75);display:none;overflow:auto;padding:16px}
#mask.on{display:block}
.card{background:#171926;border:1px solid #262A3A;border-radius:16px;padding:16px;max-width:640px;margin:0 auto}
.card h2{font-size:16px;margin:0 0 10px}
.sec{font-size:12px;color:#8B93A7;margin-top:10px}
.val{white-space:pre-wrap;font-size:14px;color:#DCE6FF}
.card img{max-width:100%;border-radius:10px;margin-top:8px;display:block}
.close{float:right;color:#8B93A7;font-size:20px;cursor:pointer}
.empty{color:#8B93A7;text-align:center;padding:40px 0}
.searchbox{display:flex;gap:6px;margin:0 0 10px;width:100%;max-width:100%}
.searchbox input{flex:1 1 0;width:0;min-width:0;background:#1A1D28;border:1px solid #262A3A;color:#E8EBF5;
  border-radius:10px;padding:8px 10px;font-size:13px;box-sizing:border-box}
.pgbtn{display:block;width:100%;margin:0 0 12px;background:#1781FF;border:0;color:#fff;
  border-radius:10px;padding:9px 0;font-size:13px;font-weight:700}
#list,.item{max-width:100%}.item{overflow:hidden}
.chips{max-width:100%}
</style></head><body>
<h1>池鱼错题</h1>
<p class=sub id=sub>正在加载…</p>
<a href="/mb" style="display:inline-flex;align-items:center;gap:6px;background:#1A2A4A;border:1px solid #3B5A9A;color:#BBD0FF;border-radius:10px;padding:8px 12px;font-size:13px;text-decoration:none;margin:0 0 8px">📐 排版 · 打印本页 →</a>
<div class=searchbox>
  <input id=q placeholder="搜题：题干 / 错因 / 题号…" oninput="render()">
</div>
<div class=searchbox>
  <input id=pg placeholder="页码，如 A01" onkeydown="if(event.key==='Enter')openPage()">
</div>
<button class=pgbtn onclick="openPage()">看这一页</button>
<div class=chips id=chips></div>
<div id=list><div class=empty>加载中…</div></div>
<div id=mask><div class=card><span class=close id=close>×</span><div id=detail></div></div></div>
<script>
var STATE = {errors:[], subjects:{}};
var cur = '';
function esc(s){return String(s==null?'':s).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]))}
function badge(s){var c = s==='已解决'?'ok':(s==='待查'?'warn':'bad');return '<span class="badge '+c+'">'+esc(s||'未解决')+'</span>'}
function render(){
  var box = document.getElementById('chips');
  var items = [['', '全部 '+STATE.errors.length]].concat(Object.keys(STATE.subjects||{}).map(function(k){return [k,k+' '+STATE.subjects[k]]}));
  box.innerHTML = items.map(function(x){return '<div class="chip '+(x[0]===cur?'on':'')+'" data-s="'+x[0]+'">'+x[1]+'</div>'}).join('');
  box.querySelectorAll('.chip').forEach(function(el){el.onclick=function(){cur=el.dataset.s;render();}});
  var kw = (document.getElementById('q').value || '').trim().toLowerCase();
  var rows = STATE.errors.filter(function(e){
    if (cur && e.subject !== cur) return false;
    if (!kw) return true;
    var hay = ((e.code||'') + ' ' + (e.subject||'') + ' ' + (e.title||'') + ' ' + (e.mistake||'') + ' ' + (e.idea||'') + ' ' + (e.answer||'')).toLowerCase();
    return hay.indexOf(kw) >= 0;
  });
  var list = document.getElementById('list');
  if (!rows.length){ list.innerHTML = '<div class=empty>还没有错题</div>'; return; }
  list.innerHTML = rows.slice().reverse().map(function(e){
    var imgs = (e.imgs||[]).length ? '📷' : '';
    return '<div class="item" data-id="'+e.id+'"><div class=top><span class=code>'+esc(e.code||e.no)+'</span>'+
      '<span>'+esc(e.subject||'')+' · '+esc(e.time||'')+' '+badge(e.status)+'</span></div>'+
      '<div class=q>'+esc(e.title||'（未填题干）')+'</div><div class=more>'+imgs+' 点开看错因和答案</div></div>';
  }).join('');
  list.querySelectorAll('.item').forEach(function(el){el.onclick=function(){show(el.dataset.id)}});
}
function show(id){
  var e = STATE.errors.filter(function(x){return x.id===id})[0];
  if (!e) return;
  var h = '<h2>'+esc(e.code||e.no)+'　'+esc(e.subject||'')+'　'+badge(e.status)+'</h2>';
  h += '<div class=sec>题干</div><div class=val>'+esc(e.title||'（空）')+'</div>';
  (e.imgs||[]).forEach(function(u){h += '<img src="'+u+'">'});
  if (e.mistake) h += '<div class=sec>错因</div><div class=val>'+esc(e.mistake)+'</div>';
  if (e.idea) h += '<div class=sec>我的理解</div><div class=val>'+esc(e.idea)+'</div>';
  if (e.answer) h += '<div class=sec>答案</div><div class=val>'+esc(e.answer)+'</div>';
  document.getElementById('detail').innerHTML = h;
  document.getElementById('mask').classList.add('on');
}
function openPage(){
  var v = (document.getElementById('pg').value || '').trim().toUpperCase();
  if (!/^[A-Z]\d+$/.test(v)) { alert('页码格式像 A01'); return; }
  window.open('/page/' + encodeURIComponent(v), '_blank');
}
document.getElementById('close').onclick = function(){document.getElementById('mask').classList.remove('on')};
document.getElementById('mask').onclick = function(ev){if(ev.target.id==='mask')this.classList.remove('on')};
fetch('/api/state', {cache:'no-store'}).then(function(r){return r.json()}).then(function(j){
  STATE = j;
  document.getElementById('sub').textContent = '共 '+j.total+' 道错题 · '+(j.lan_ip||'');
  render();
}).catch(function(){document.getElementById('sub').textContent='连不上电脑，确认同一个 Wi-Fi'});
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
        for arr in (e.get("field_images") or {}).values():
            for x in (arr or []):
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
            elif p == "/api/print/status":
                st = _load_pstate()
                items = []
                for k, v in st.items():
                    if v.get("pending"):
                        items.append({
                            "key": k,
                            "subject": k.split("|")[0],
                            "last_odd": v.get("last_odd"),
                            "next_even": v.get("next_even"),
                            "even_pages": v.get("even_pages"),
                            "ts": v.get("ts"),
                        })
                self._json({"ok": True, "pending": items})
            elif p == "/api/page/thumb":
                import hashlib as _hl, shutil as _sh
                ids_s = (q.get("ids") or [""])[0]
                pgc = (q.get("page_code") or [""])[0]
                _hk = _hl.md5((ids_s + "|" + pgc).encode("utf-8")).hexdigest()[:16]
                _td = os.path.join(DATA_DIR, "thumbs")
                os.makedirs(_td, exist_ok=True)
                _fn = os.path.join(_td, _hk + ".png")
                _fresh = os.path.exists(_fn) and (time.time() - os.path.getmtime(_fn) < 1800)
                if not _fresh:
                    try:
                        if ids_s:
                            qq = {"ids": [ids_s], "page_code": [pgc], "mode": ["answer"],
                                  "bind": ["20"], "per_page": ["0"], "interactive": ["0"]}
                        else:
                            qq = {"blank": ["1"]}
                        hh = _html(qq)
                        _hd, _pp = _split_pages(hh)
                        if _pp:
                            pngs, tmpd = _html_to_pngs(_pages_html(_hd, _pp[:1]))
                            if pngs:
                                _sh.copyfile(pngs[0], _fn)
                    except BaseException:
                        pass
                if os.path.exists(_fn):
                    with open(_fn, "rb") as _f:
                        _bytes = _f.read()
                    self._send(_bytes, "image/png", 200, {"Cache-Control": "no-store"})
                else:
                    self._send(b"", "image/png", 500)
            elif p == "/api/page/current":
                d = _load_draft()
                self._json(_draft_payload(d if d.get("ids") else {"ids": []}))
            elif p == "/api/pages":
                qs = (q.get("q") or [""])[0].strip().lower()
                pages = _load_pages()
                if qs:
                    pages = [p for p in pages
                             if qs in (p.get("code") or "").lower()
                             or qs in (p.get("subject") or "").lower()]
                pages.sort(key=lambda p: (p.get("letter") or "", int(p.get("no") or 0)))
                self._json({"ok": True, "pages": pages})
            elif p == "/api/page/printers":
                self._json({"ok": True, "printers": _list_printers()})
            elif p.startswith("/page/"):
                code = p[len("/page/"):].strip().upper()
                snap = os.path.join(_PAGES_DIR, code + ".html")
                if os.path.exists(snap):
                    with io.open(snap, encoding="utf-8") as f:
                        self._send(f.read(), "text/html; charset=utf-8", 200,
                                   {"Cache-Control": "no-store"})
                else:
                    self._json({"ok": False, "error": "找不到页面 " + code}, 404)
            elif p == "/api/printers":
                self._json({"ok": True, "printers": _list_printers()})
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
            elif p == "/export/mini.pdf":
                data = _mini_pdf(q)
                self._send(data, "application/pdf", 200,
                           {"Content-Disposition": "attachment; filename*=UTF-8''%s"
                            % urllib.parse.quote("双面测试-极简.pdf")})
            elif p == "/export/test.pdf":
                data = _test_pdf(q)
                self._send(data, "application/pdf", 200,
                           {"Content-Disposition": "attachment; filename*=UTF-8''%s"
                            % urllib.parse.quote("双面测试页.pdf")})
            elif p == "/export/docx":
                data = _docx(q)
                fname = urllib.parse.quote("错题卡.docx")
                self._send(data, "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                           200, {"Content-Disposition": "attachment; filename*=UTF-8''%s" % fname})
            elif p == "/lan/info":
                self._json({"ok": True, "name": "池鱼Study电脑端", "errors": len(_errs()), "ip": _lan_ip()})
            elif p == "/lan/export":
                self._send(lan_sync.build_zip(DATA_DIR) if lan_sync else b"", "application/zip")
            elif p in ("/m", "/m/"):
                self._send(VIEW_HTML, "text/html; charset=utf-8", 200,
                           {"Cache-Control": "no-store, must-revalidate"})
            elif p in ("/mb", "/mb/"):
                self._send(MOBILE_LAYOUT_HTML, "text/html; charset=utf-8", 200,
                           {"Cache-Control": "no-store, must-revalidate"})
            elif p in ("/phone", "/phone/"):
                self._send(PHONE_HTML, "text/html; charset=utf-8", 200, {"Cache-Control": "no-store, must-revalidate"})
            elif p == "/phone/manifest.json":
                self._send(PHONE_MANIFEST, "application/manifest+json; charset=utf-8")
            elif p == "/phone/icon.png":
                self._send(_phone_icon_png(), "image/png")
            elif p == "/api/notes":
                self._json(_note_payload())
            elif p == "/api/ai/config":
                self._json(_ai_public_cfg())
            elif p == "/api/export/backup":
                import zipfile as _zipf
                _ts = time.strftime("%Y%m%d_%H%M%S")
                _tmp = os.path.join(DATA_DIR, "_export_%s.zip" % _ts)
                try:
                    _pick_files = {"errors.jsonl", "notes.jsonl", "recycle.jsonl", "pages.jsonl",
                                   "vocabulary.jsonl", "learning_events.jsonl"}
                    _pick_dirs = {"images", "pages"}
                    with _zipf.ZipFile(_tmp, "w", _zipf.ZIP_DEFLATED) as _zf:
                        for _fn in sorted(_pick_files):
                            _fp = os.path.join(DATA_DIR, _fn)
                            if os.path.exists(_fp):
                                _zf.write(_fp, _fn)
                        for _dn in sorted(_pick_dirs):
                            _dp = os.path.join(DATA_DIR, _dn)
                            if not os.path.isdir(_dp):
                                continue
                            for _root, _dirs, _files in os.walk(_dp):
                                for _f in _files:
                                    if _f.startswith("."):
                                        continue
                                    _full = os.path.join(_root, _f)
                                    _zf.write(_full, os.path.relpath(_full, DATA_DIR))
                    with open(_tmp, "rb") as _fh:
                        _zdata = _fh.read()
                finally:
                    try:
                        os.remove(_tmp)
                    except BaseException:
                        pass
                self._send(_zdata, "application/zip", 200,
                           {"Content-Disposition": "attachment; filename*=UTF-8''%s" %
                            urllib.parse.quote("池鱼Study备份_%s.zip" % _ts)})
            elif p == "/api/export/archive":
                rows = _errs()
                lines = ["# 池鱼错题本档案\n"]
                for e in rows:
                    lines.append("## %s %s %s" % (e.get("code") or ("%03d" % int(e.get("no") or 0)),
                                                  e.get("subject") or "", e.get("status") or ""))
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
                           {"Content-Disposition": "attachment; filename*=UTF-8''%s"
                            % urllib.parse.quote("错题档案.md")})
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
            with _DATA_LOCK:
                if p == "/api/update":
                    obj = json.loads(body.decode("utf-8") or "{}")
                    eid = obj.get("id")
                    fields = obj.get("fields") or {}
                    rows = _errs()
                    for e in rows:
                        if _key(e) == eid:
                            old_sub = e.get("subject") or ""
                            for k, v in fields.items():
                                if k in ("subject", "original", "mistake", "idea",
                                         "answer", "status", "no", "figs", "show_photo"):
                                    e[k] = v
                            if "status" in fields:
                                e["status"] = fields["status"]
                            # 学科变了 → 重新编号，题号跟学科保持一致
                            new_sub = e.get("subject") or ""
                            if new_sub != old_sub:
                                others = [x for x in rows if x is not e]
                                e["no"] = _free_no(others, new_sub)
                                e["code"] = _make_code(new_sub, e["no"])
                            else:
                                e["code"] = _make_code(new_sub, e.get("no") or 0)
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
                elif p == "/api/layout/preset":
                    if _printing():
                        self._json({"ok": False, "error": "正在打印中，暂时不能改排版"}, 409)
                        return
                    obj = json.loads(body.decode("utf-8") or "{}")
                    preset = obj.get("preset") or "auto"
                    try:
                        bind = float(obj.get("bind") or 20)
                    except BaseException:
                        bind = 20.0
                    content_w = 210.0 - bind - 10.0
                    gap = 2.5
                    rows = _errs()
                    for e in rows:
                        if preset in ("clear", "auto"):
                            e.pop("block_w", None)
                            e.pop("block_h", None)
                            e.pop("card_h", None)
                            e["wide"] = "full"
                        elif preset == "full":
                            e["wide"] = "full"
                            e.pop("block_w", None)
                        elif preset == "half":
                            e["wide"] = "half"
                            e.pop("block_w", None)
                        elif preset == "third":
                            e["wide"] = "full"
                            e["block_w"] = round((content_w - 2 * gap) / 3.0, 1)
                    _save_errs(rows)
                    self._json({"ok": True, "preset": preset, "count": len(rows)})
                elif p == "/api/block/batch":
                    obj = json.loads(body.decode("utf-8") or "{}")
                    items = obj.get("items") or []
                    rows = _errs()
                    idx = {_key(e): e for e in rows}
                    n = 0
                    for it in items:
                        e = idx.get(str(it.get("id")))
                        if not e:
                            continue
                        try:
                            h = float(it.get("h") or 0)
                        except BaseException:
                            continue
                        if h > 0:
                            e["block_h"] = round(h, 1)
                        n += 1
                    _save_errs(rows)
                    self._json({"ok": True, "count": n})
                elif p == "/api/block":
                    if _printing():
                        self._json({"ok": False, "error": "正在打印中，暂时不能改排版"}, 409)
                        return
                    obj = json.loads(body.decode("utf-8") or "{}")
                    eid = obj.get("id")
                    rows = _errs()
                    for e in rows:
                        if _key(e) == eid:
                            if obj.get("wide") is not None:
                                e["wide"] = obj["wide"]
                                e["block_w"] = 0
                            if obj.get("w") is not None:
                                vw = float(obj["w"] or 0)
                                # 宽度变了，旧高度不再适用 → 清掉让它按内容重算
                                e.pop("block_h", None)
                                e.pop("card_h", None)
                                if vw < 0:
                                    e["wide"] = "half"
                                    e["block_w"] = 0
                                else:
                                    e["block_w"] = vw
                            if obj.get("h") is not None:
                                e["block_h"] = float(obj["h"] or 0)
                            if obj.get("cols") is not None:
                                e["cols"] = int(obj["cols"])
                            if obj.get("field_h") is not None:
                                e["field_h"] = dict(obj["field_h"])
                            if obj.get("hide") is not None:
                                e["hide"] = list(obj["hide"])
                            break
                    _save_errs(rows)
                    self._json({"ok": True})
                elif p == "/api/image/delete":
                    obj = json.loads(body.decode("utf-8") or "{}")
                    fn = str(obj.get("file") or "")
                    used = False
                    for e in _errs():
                        if fn in (e.get("images") or []):
                            used = True
                            break
                        for arr in (e.get("field_images") or {}).values():
                            if fn in (arr or []):
                                used = True
                                break
                        if used:
                            break
                    if not fn or used:
                        self._json({"ok": False, "error": "已被错题引用，不能删"}, 400)
                        return
                    fp = os.path.join(_img_dir(), os.path.basename(fn))
                    try:
                        if os.path.exists(fp):
                            os.remove(fp)
                        self._json({"ok": True})
                    except BaseException as ex:
                        self._json({"ok": False, "error": str(ex)}, 500)
                elif p == "/api/print/status/clear":
                    obj = json.loads(body.decode("utf-8") or "{}")
                    key = (str(obj.get("subject") or "") or "全部") + "|" + str(obj.get("mode") or "remind")
                    st = _load_pstate()
                    st.pop(key, None)
                    _save_pstate(st)
                    try:
                        os.remove(_PENDING_EVEN)
                    except BaseException:
                        pass
                    self._json({"ok": True})
                elif p == "/api/print/clear":
                    import subprocess
                    ps = ("Get-Printer | ForEach-Object { $n=$_.Name; "
                          "Get-PrintJob -PrinterName $n -ErrorAction SilentlyContinue | "
                          "ForEach-Object { Remove-PrintJob -PrinterName $n -Id $_.Id -ErrorAction SilentlyContinue } }; "
                          "(Get-Printer | ForEach-Object { (Get-PrintJob -PrinterName $_.Name -ErrorAction SilentlyContinue | Measure-Object).Count } | Measure-Object -Sum).Sum")
                    try:
                        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                                           capture_output=True, text=True, timeout=120,
                                           creationflags=0x08000000)
                        left = (r.stdout or "").strip().splitlines()
                        left = int(left[-1]) if left and left[-1].strip().isdigit() else 0
                        self._json({"ok": True, "left": left})
                    except BaseException as ex:
                        self._json({"ok": False, "error": str(ex)[:200]}, 500)
                elif p == "/api/print":
                    if _printing():
                        self._json({"ok": False, "error": "正在打印中，请稍候…"}, 409)
                        return
                    _set_printing(True)
                    try:
                        obj = json.loads(body.decode("utf-8") or "{}")
                        try:
                            import hashlib as _hl
                            _raw = body if isinstance(body, (bytes, bytearray)) else str(body or "").encode("utf-8")
                            _h = _hl.md5(_raw).hexdigest()
                            if _LAST_PRINT["hash"] == _h and (time.time() - _LAST_PRINT["ts"]) < 8:
                                self._json({"ok": False, "error": "刚刚已提交过同样的打印，请稍候再点"}, 409)
                                return
                            _LAST_PRINT["hash"] = _h
                            _LAST_PRINT["ts"] = time.time()
                        except BaseException:
                            pass
                        subject = str(obj.get("subject") or "")
                        duplex = str(obj.get("duplex") or "")
                        mode = str(obj.get("mode") or "remind")
                        key = (subject or "全部") + "|" + mode
                        q2 = {
                            "mode": [mode],
                            "per_page": [str(obj.get("per_page") or 0)],
                            "bind": [str(obj.get("bind") or 20)],
                            "subject": [subject],
                            "unprinted": ["1" if obj.get("unprinted") else "0"],
                            "mark_printed": ["1" if obj.get("mark_printed") else "0"],
                            "duplex": [""],
                            "even_reverse": ["1" if obj.get("even_reverse", True) else "0"],
                        }
                        try:
                            printer = str(obj.get("printer") or "").strip()
                            if not printer:
                                for pr in _list_printers():
                                    if pr["default"]:
                                        printer = pr["name"]
                                        break
                            if not printer:
                                printer = "Xiaomi Inkjet 192.168.1.9"
                            st = _load_pstate()

                            # 续打偶数页：优先用上次保存的快照（保证和已打的正面一致）
                            if duplex == "even":
                                pend = st.get(key) or {}
                                if pend.get("pending") and os.path.exists(_PENDING_EVEN):
                                    with io.open(_PENDING_EVEN, encoding="utf-8") as f:
                                        html = f.read()
                                    note = "续打上次未完成的背面"
                                else:
                                    html, rows = _doc_html(q2)
                                    head, pages = _split_pages(html)
                                    ev = [p for i, p in enumerate(pages) if i % 2 == 1]
                                    if not ev:
                                        self._json({"ok": False, "error": "没有偶数页可打"}, 400)
                                        return
                                    html = _pages_html(head, list(reversed(ev)))
                                    note = "新的一份偶数页"
                                pngs, tmpd = _html_to_pngs(html)
                                if not pngs:
                                    self._json({"ok": False, "error": "页面渲染失败"}, 500)
                                    return
                                n = _print_pngs(pngs, printer)
                                if q2["mark_printed"][0] == "1":
                                    try:
                                        _ids = set(pend.get("ids") or [])
                                        _all = _errs()
                                        _target = [x for x in _all if _key(x) in _ids] if _ids else _all
                                        if _target:
                                            _mark_printed(_target)
                                    except BaseException:
                                        pass
                                st.pop(key, None)
                                _save_pstate(st)
                                try:
                                    os.remove(_PENDING_EVEN)
                                except BaseException:
                                    pass
                                self._json({"ok": True, "pages": n, "printer": printer,
                                            "note": note})
                                return

                            html, rows = _doc_html(q2)
                            head, pages = _split_pages(html)
                            if not pages:
                                self._json({"ok": False, "error": "没有可打印的错题"}, 400)
                                return

                            if duplex == "odd":
                                odd = [p for i, p in enumerate(pages) if i % 2 == 0]
                                ev = [p for i, p in enumerate(pages) if i % 2 == 1]
                                if not odd:
                                    self._json({"ok": False, "error": "没有奇数页可打"}, 400)
                                    return
                                run_html = _pages_html(head, odd)
                                # 保存偶数面快照，供下次续打
                                if ev:
                                    with io.open(_PENDING_EVEN, "w", encoding="utf-8") as f:
                                        f.write(_pages_html(head, list(reversed(ev))))
                                    st[key] = {
                                        "pending": True,
                                        "ids": [_key(x) for x in rows],
                                        "total": len(pages),
                                        "odd_pages": len(odd),
                                        "even_pages": len(ev),
                                        "last_odd": 2 * len(odd) - 1,
                                        "next_even": 2 * len(odd),
                                        "ts": time.strftime("%Y-%m-%d %H:%M"),
                                        "printer": printer,
                                    }
                                    _save_pstate(st)
                                pngs, tmpd = _html_to_pngs(run_html)
                                if not pngs:
                                    self._json({"ok": False, "error": "页面渲染失败"}, 500)
                                    return
                                n = _print_pngs(pngs, printer)
                                self._json({"ok": True, "pages": n, "printer": printer,
                                            "note": "奇数页", "pending_even": len(ev)})
                                return

                            # 单面
                            pngs, tmpd = _html_to_pngs(html)
                            if not pngs:
                                self._json({"ok": False, "error": "页面渲染失败"}, 500)
                                return
                            n = _print_pngs(pngs, printer)
                            if q2["mark_printed"][0] == "1":
                                _mark_printed(rows)
                            self._json({"ok": True, "pages": n, "printer": printer, "note": "单面"})
                        except BaseException as ex:
                            self._json({"ok": False, "error": str(ex)[:300]}, 500)
                    finally:
                        _set_printing(False)
                elif p == "/api/attach":
                    obj = json.loads(body.decode("utf-8") or "{}")
                    eid = obj.get("id")
                    field = str(obj.get("field") or "original")
                    fn = str(obj.get("file") or "")
                    if field not in ("original", "mistake", "idea", "answer"):
                        field = "original"
                    rows = _errs()
                    ok = False
                    for e in rows:
                        if _key(e) == eid:
                            fi = e.get("field_images") or {}
                            arr = list(fi.get(field) or [])
                            if fn and fn not in arr:
                                arr.append(fn)
                            fi[field] = arr
                            e["field_images"] = fi
                            ok = True
                            break
                    if ok:
                        _save_errs(rows)
                    self._json({"ok": ok})
                elif p == "/api/detach":
                    obj = json.loads(body.decode("utf-8") or "{}")
                    eid = obj.get("id")
                    field = str(obj.get("field") or "original")
                    fn = str(obj.get("file") or "")
                    rows = _errs()
                    for e in rows:
                        if _key(e) == eid:
                            fi = e.get("field_images") or {}
                            fi[field] = [x for x in (fi.get(field) or []) if x != fn]
                            e["field_images"] = fi
                            break
                    _save_errs(rows)
                    self._json({"ok": True})
                elif p == "/api/cardheight":
                    obj = json.loads(body.decode("utf-8") or "{}")
                    eid = obj.get("id")
                    h = float(obj.get("h") or 0)
                    rows = _errs()
                    for e in rows:
                        if _key(e) == eid:
                            e["card_h"] = h
                            e["block_h"] = h
                            break
                    _save_errs(rows)
                    self._json({"ok": True, "h": h})
                elif p == "/api/ai/config":
                    obj = json.loads(body.decode("utf-8") or "{}")
                    cfg = _ai_cfg()
                    # 不允许从局域网接口改 base_url，避免把密钥转发到第三方地址。
                    for k in ("api_key", "model"):
                        if obj.get(k):
                            cfg[k] = obj[k]
                    _ai_save_cfg(cfg)
                    self._json({"ok": True})
                elif p == "/api/ocr":
                    obj = json.loads(body.decode("utf-8") or "{}")
                    eid = obj.get("id")
                    fn = obj.get("file")
                    subj_hint = obj.get("subject") or ""
                    if not fn and eid:
                        for e in _errs():
                            if _key(e) == eid:
                                imgs = e.get("images") or []
                                fn = imgs[0] if imgs else ""
                                subj_hint = e.get("subject") or subj_hint
                                break
                    if not fn:
                        self._json({"ok": False, "error": "没有图片"}, 400)
                        return
                    res = _ai_ocr(fn, subj_hint)
                    if res.get("ok") and eid:
                        rows = _errs()
                        for e in rows:
                            if _key(e) == eid:
                                if res.get("original"):
                                    e["original"] = res["original"]
                                if isinstance(res.get("figs"), list):
                                    e["figs"] = res["figs"]
                                if res.get("subject"):
                                    old_sub = e.get("subject") or ""
                                    e["subject"] = res["subject"]
                                    if old_sub != res["subject"]:
                                        e["no"] = _next_no([x for x in rows if x is not e], res["subject"])
                                        e["code"] = _make_code(res["subject"], e["no"])
                                break
                        _save_errs(rows)
                        res["code"] = None
                    self._json(res)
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
                        "event_id": _uid("npc"),
                    })
                    _save_notes(rows)
                    self._json({"ok": True})
                elif p == "/api/notes/delete":
                    obj = json.loads(body.decode("utf-8") or "{}")
                    nid = obj.get("id")
                    rows = [n for n in _notes() if str(n.get("event_id")) != str(nid)]
                    _save_notes(rows)
                    self._json({"ok": True})
                elif p == "/api/import/backup":
                    import zipfile as _zipf
                    if not body or len(body) < 50:
                        self._json({"ok": False, "error": "没有收到 zip 文件"}, 400)
                        return
                    try:
                        _zf = _zipf.ZipFile(io.BytesIO(body))
                    except BaseException:
                        self._json({"ok": False, "error": "不是有效的 zip 文件"}, 400)
                        return
                    _names = _zf.namelist()
                    for _n in _names:
                        if _n.startswith("/") or ".." in _n.replace("\\", "/").split("/"):
                            self._json({"ok": False, "error": "zip 内含越界路径"}, 400)
                            return
                    _stats = {"errors": 0, "notes": 0, "images": 0, "pages": 0}

                    def _zjsonl(_name):
                        try:
                            _raw = _zf.read(_name).decode("utf-8-sig")
                        except BaseException:
                            return None
                        _out = []
                        for _line in _raw.splitlines():
                            _line = _line.strip()
                            if not _line:
                                continue
                            try:
                                _out.append(json.loads(_line))
                            except BaseException:
                                pass
                        return _out

                    _src = _zjsonl("errors.jsonl")
                    if _src:
                        _cur = _errs()
                        _have = {_key(e) for e in _cur}
                        for _e in _src:
                            _k = _key(_e)
                            if _k not in _have:
                                _cur.append(_e)
                                _have.add(_k)
                                _stats["errors"] += 1
                        if _stats["errors"]:
                            _save_errs(_cur)
                    _srcn = _zjsonl("notes.jsonl")
                    if _srcn:
                        try:
                            _curn = _notes()
                        except BaseException:
                            _curn = []
                        _haven = {str(n.get("event_id") or n.get("id") or "") for n in _curn}
                        for _nrec in _srcn:
                            _nk = str(_nrec.get("event_id") or _nrec.get("id") or "")
                            if _nk and _nk not in _haven:
                                _curn.append(_nrec)
                                _haven.add(_nk)
                                _stats["notes"] += 1
                        if _stats["notes"]:
                            try:
                                _save_notes(_curn)
                            except BaseException:
                                pass
                    _imdir = os.path.join(DATA_DIR, "images")
                    os.makedirs(_imdir, exist_ok=True)
                    for _n in _names:
                        if _n.startswith("images/") and not _n.endswith("/"):
                            _bn = os.path.basename(_n)
                            if not _bn:
                                continue
                            _dest = os.path.join(_imdir, _bn)
                            if not os.path.exists(_dest):
                                try:
                                    with open(_dest, "wb") as _fh:
                                        _fh.write(_zf.read(_n))
                                    _stats["images"] += 1
                                except BaseException:
                                    pass
                    _psrc = _zjsonl("pages.jsonl")
                    if _psrc:
                        _pc = _load_pages()
                        _pcodes = {p.get("code") for p in _pc}
                        _pdir = os.path.join(DATA_DIR, "pages")
                        os.makedirs(_pdir, exist_ok=True)
                        for _rec in _psrc:
                            _code = str(_rec.get("code") or "")
                            if not _code or _code in _pcodes:
                                continue
                            for _ext in ("png", "pdf"):
                                _zn = "pages/%s.%s" % (_code, _ext)
                                if _zn in _names:
                                    try:
                                        with open(os.path.join(_pdir, _code + "." + _ext), "wb") as _fh:
                                            _fh.write(_zf.read(_zn))
                                    except BaseException:
                                        pass
                            _pc.append(_rec)
                            _pcodes.add(_code)
                            _stats["pages"] += 1
                        if _stats["pages"]:
                            _save_pages(_pc)
                    _zf.close()
                    self._json({"ok": True, "stats": _stats})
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
                    auto = (q.get("auto") or [""])[0] == "1"
                    subj = (q.get("subject") or ["待分类"])[0] or "待分类"
                    res = {"ok": True, "file": fn, "url": "/img/" + fn}
                    if auto:
                        rec = _new_error({"subject": subj, "images": [fn]})
                        res["code"] = rec.get("code")
                        res["no"] = rec.get("no")
                        # 后台自动 AI 识别（不阻塞手机上传）
                        def _bg(rec_id=rec.get("event_id"), f=fn, hint=subj):
                            try:
                                time.sleep(0.5)
                                r = _ai_ocr(f, hint)
                                if not r.get("ok"):
                                    print("[OCR] 第一次失败 %s: %s，重试" % (f, r.get("error")))
                                    time.sleep(1.5)
                                    r = _ai_ocr(f, hint)
                                if not r.get("ok"):
                                    print("[OCR] 最终失败 %s: %s" % (f, r.get("error")))
                                    return
                                with _DATA_LOCK:   # 后台线程也要加锁，避免并发 OCR 互相覆盖
                                    rows = _errs()
                                    for e in rows:
                                        if str(e.get("event_id")) == str(rec_id):
                                            if r.get("original"):
                                                e["original"] = r["original"]
                                            if r.get("subject") and r["subject"] != (e.get("subject") or ""):
                                                e["subject"] = r["subject"]
                                                e["no"] = _free_no([x for x in rows if x is not e], r["subject"])
                                                e["code"] = _make_code(r["subject"], e["no"])
                                            if isinstance(r.get("figs"), list):
                                                e["figs"] = r["figs"]
                                            break
                                    _save_errs(rows)
                                print("[OCR] 完成 %s" % f)
                            except BaseException as _be:
                                print("[OCR] 异常 %s: %s" % (f, _be))
                        threading.Thread(target=_bg, daemon=True).start()
                    self._json(res)
                elif p == "/api/create":
                    _obj0 = json.loads(body.decode("utf-8") or "{}")
                    _has = any(str(_obj0.get(k) or "").strip() for k in
                               ("original", "mistake", "idea", "answer"))
                    _has = _has or bool(_obj0.get("images"))
                    if not _has:
                        self._json({"ok": False, "error": "内容是空的，没有建题"}, 400)
                        return
                    obj = json.loads(body.decode("utf-8") or "{}")
                    rec = _new_error(obj)
                    self._json({"ok": True, "no": rec["no"]})
                elif p == "/api/printed/clear":
                    rows = _errs()
                    for e in rows:
                        e["printed"] = False
                        e.pop("printed_at", None)
                    _save_errs(rows)
                    self._json({"ok": True, "count": len(rows)})
                elif p == "/api/page/add":
                    obj = json.loads(body.decode("utf-8") or "{}")
                    eid = str(obj.get("id") or "")
                    d = _load_draft()
                    ids = list(d.get("ids") or [])
                    byid = {_key(e): e for e in _errs()}
                    e = byid.get(eid)
                    if not e:
                        self._json({"ok": False, "error": "题不存在"}, 404)
                        return
                    if eid in ids:
                        self._json(_draft_payload(d))
                        return
                    esub = (e.get("subject") or "未分类").strip() or "未分类"
                    if ids and d.get("subject") and esub != d.get("subject"):
                        self._json({"ok": False, "full": True,
                                    "error": "本页是「%s」，不能混入「%s」的题。先打印本页，再开新页。" % (d.get("subject"), esub)}, 400)
                        return
                    trial = ids + [eid]
                    trows = [byid[i] for i in trial if i in byid]
                    lay = wb.Layout(bind_mm=20, mode="answer", per_page=0)
                    if len(lay.pack(trows)) > 1:
                        self._json({"ok": False, "full": True,
                                    "error": "本页已经放满了，再加就放不下。请先点「打印本页」，下一页会自动开始。"}, 400)
                        return
                    d["ids"] = trial
                    d["subject"] = esub
                    d.pop("code", None)
                    d = _draft_ensure_code(d)
                    _save_draft(d)
                    self._json(_draft_payload(d))
                elif p == "/api/page/remove":
                    obj = json.loads(body.decode("utf-8") or "{}")
                    eid = str(obj.get("id") or "")
                    d = _load_draft()
                    d["ids"] = [x for x in (d.get("ids") or []) if x != eid]
                    if not d["ids"]:
                        d = {}
                    _save_draft(d)
                    self._json(_draft_payload(_load_draft() or {"ids": []}))
                elif p == "/api/page/move":
                    obj = json.loads(body.decode("utf-8") or "{}")
                    eid = str(obj.get("id") or "")
                    direction = str(obj.get("dir") or "up")
                    d = _load_draft()
                    ids = list(d.get("ids") or [])
                    if eid in ids:
                        i = ids.index(eid)
                        j = i - 1 if direction == "up" else i + 1
                        if 0 <= j < len(ids):
                            ids[i], ids[j] = ids[j], ids[i]
                            d["ids"] = ids
                            _save_draft(d)
                    self._json(_draft_payload(d if d.get("ids") else {"ids": []}))
                elif p == "/api/page/clear":
                    _save_draft({})
                    self._json(_draft_payload({"ids": []}))
                elif p == "/api/page/print":
                    obj = json.loads(body.decode("utf-8") or "{}")
                    d = _load_draft()
                    rows = _draft_rows(d)
                    if not rows:
                        self._json({"ok": False, "error": "本页还是空的，先从侧边栏加几道题"}, 400)
                        return
                    d = _draft_ensure_code(d)
                    subject = d.get("subject") or (rows[0].get("subject") or "未分类")
                    code = d.get("code") or _page_code_of(subject, _next_page_no(subject))
                    q2 = {"mode": ["answer"], "per_page": ["0"], "bind": ["20"],
                          "subject": [subject], "ids": [",".join(_key(e) for e in rows)],
                          "unprinted": ["0"], "mark_printed": ["0"],
                          "duplex": [""], "even_reverse": ["1"]}
                    printer = str(obj.get("printer") or "").strip() if isinstance(obj, dict) else ""
                    if not printer:
                        for pr in _list_printers():
                            if pr["default"]:
                                printer = pr["name"]
                                break
                    if not printer:
                        printer = "Xiaomi Inkjet 192.168.1.9"
                    _dry = bool(obj.get("dry")) if isinstance(obj, dict) else False
                    try:
                        html, _r = _doc_html(q2, page_code=code)
                        pngs, tmpd = _html_to_pngs(html)
                        if not pngs:
                            self._json({"ok": False, "error": "页面渲染失败"}, 500)
                            return
                        n = len(pngs) if _dry else _print_pngs(pngs, printer)
                        os.makedirs(_PAGES_DIR, exist_ok=True)
                        snap = os.path.join(_PAGES_DIR, code + ".html")
                        with io.open(snap, "w", encoding="utf-8") as f:
                            f.write(html)
                        now = time.strftime("%Y-%m-%d %H:%M")
                        rec = {"code": code, "subject": subject, "letter": _page_letter(subject),
                               "no": int(d.get("no") or 0), "ids": [_key(e) for e in rows],
                               "count": len(rows), "created": now,
                               "printed": 0 if _dry else 1,
                               "last_printed": "" if _dry else now,
                               "prints": [] if _dry else [now],
                               "printer": "" if _dry else printer}
                        pages = [x for x in _load_pages() if x.get("code") != code] + [rec]
                        _save_pages(pages)
                        allrows = _errs()
                        idset = set(rec["ids"])
                        for e in allrows:
                            if _key(e) in idset:
                                e["page_code"] = code
                        _save_errs(allrows)
                        _save_draft({})
                        self._json({"ok": True, "code": code, "pages": n, "printer": printer,
                                    "count": len(rows), "record": rec, "dry": _dry})
                    except BaseException as ex:
                        self._json({"ok": False, "error": str(ex)[:300]}, 500)
                elif p == "/api/page/reprint":
                    obj = json.loads(body.decode("utf-8") or "{}")
                    code = str(obj.get("code") or "").strip().upper()
                    snap = os.path.join(_PAGES_DIR, code + ".html")
                    if not os.path.exists(snap):
                        self._json({"ok": False, "error": "找不到页面 %s 的快照" % code}, 404)
                        return
                    with io.open(snap, encoding="utf-8") as f:
                        html = f.read()
                    printer = str(obj.get("printer") or "").strip()
                    if not printer:
                        for pr in _list_printers():
                            if pr["default"]:
                                printer = pr["name"]
                                break
                    if not printer:
                        printer = "Xiaomi Inkjet 192.168.1.9"
                    try:
                        pngs, tmpd = _html_to_pngs(html)
                        if not pngs:
                            self._json({"ok": False, "error": "页面渲染失败"}, 500)
                            return
                        n = _print_pngs(pngs, printer)
                        now = time.strftime("%Y-%m-%d %H:%M")
                        pages = _load_pages()
                        for p in pages:
                            if p.get("code") == code:
                                p["printed"] = int(p.get("printed") or 0) + 1
                                p["last_printed"] = now
                                pr = list(p.get("prints") or [])
                                pr.append(now)
                                p["prints"] = pr[-50:]
                        _save_pages(pages)
                        self._json({"ok": True, "code": code, "pages": n, "printer": printer})
                    except BaseException as ex:
                        self._json({"ok": False, "error": str(ex)[:300]}, 500)
                elif p == "/api/page/copy":
                    obj = json.loads(body.decode("utf-8") or "{}")
                    code = str(obj.get("code") or "").strip().upper()
                    rec = _page_record(code)
                    if not rec:
                        self._json({"ok": False, "error": "找不到页面 " + code}, 404)
                        return
                    d = {"subject": rec.get("subject") or "", "ids": list(rec.get("ids") or [])}
                    d = _draft_ensure_code(d)
                    _save_draft(d)
                    self._json(_draft_payload(d))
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


def _ensure_ids():
    """修复历史数据里重复/缺失的 event_id（同毫秒创建会撞车）。"""
    try:
        rows = _errs()
        seen = set()
        changed = False
        for e in rows:
            eid = str(e.get("event_id") or "").strip()
            if not eid or eid in seen:
                e["event_id"] = _uid("pc")
                changed = True
            seen.add(e["event_id"])
        if changed:
            _save_errs(rows)
            print("[启动] 已修复 %d 条重复/缺失的 event_id" % len(rows))
    except BaseException:
        pass


def _ensure_codes():
    """老数据没有 code 的，补上并写回文件。"""
    try:
        rows = _errs()
        changed = False
        for e in rows:
            if not e.get("code"):
                e["code"] = _make_code(e.get("subject"), e.get("no") or 0)
                changed = True
        if changed:
            _save_errs(rows)
            print("[启动] 已补齐 %d 条旧题号" % sum(1 for e in rows if e.get("code")))
    except BaseException:
        pass


def main():
    global DATA_DIR
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=None)
    ap.add_argument("--port", type=int, default=8766)
    a = ap.parse_args()
    if a.dir:
        DATA_DIR = os.path.abspath(a.dir)
    os.makedirs(DATA_DIR, exist_ok=True)
    _ensure_ids()
    _ensure_codes()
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
