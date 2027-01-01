# -*- coding: utf-8 -*-
"""池鱼错题 · 电脑端工作台

读手机导出的备份 zip（或 data 目录），生成适合 A4 打印的 PDF / Word。

用法：
  python workbench.py --zip 池鱼Study备份_xxx.zip --subject 数学 --mode remind --out 数学错题.pdf
  python workbench.py --dir data --subject 全部 --mode answer --format both --out 错题

参数：
  --zip / --dir   数据来源（备份 zip 或 data 目录）
  --subject       学科（默认 全部）
  --mode          remind(提醒卡) / answer(答案版) / question(题目版)
  --per-page      每页题数 1/2/3/4/6；0=自动填满（默认 0）
  --format        pdf / docx / both（默认 pdf）
  --out           输出文件名（不含扩展名，或带扩展名）
  --bind          装订边 mm（默认 20）
"""
import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

from PIL import ImageFont

FONT_PATH = r"C:\Windows\Fonts\msyh.ttc"
FONT_BOLD = r"C:\Windows\Fonts\msyhbd.ttc"
EDGE_LIST = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

MM2PX = 96 / 25.4          # CSS px per mm（96dpi）
A4_W, A4_H = 210.0, 297.0


# ---------- 读数据 ----------
def load_errors(src):
    """src 可以是备份 zip 或 data 目录。返回 (errors, 解压/数据目录)"""
    if os.path.isdir(src):
        base = os.path.abspath(src)
    else:
        base = tempfile.mkdtemp(prefix="cuoti_")
        with zipfile.ZipFile(src, "r") as zf:
            zf.extractall(base)
    errs = []
    p = os.path.join(base, "errors.jsonl")
    if os.path.exists(p):
        with io.open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    errs.append(json.loads(line))
                except BaseException:
                    pass
    return errs, base


def eno(e, i):
    v = e.get("no")
    return int(v) if str(v or "").isdigit() else i


def title_of(e):
    for k in ("original", "question", "title", "q"):
        v = e.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return "（未填题干）"


# ---------- 文本测量 ----------
def _font(size_px, bold=False):
    try:
        return ImageFont.truetype(FONT_BOLD if bold else FONT_PATH, int(size_px))
    except BaseException:
        return ImageFont.load_default()


def measure_lines(text, font, max_w_px):
    """按像素宽度算占几行（含手动换行）"""
    n = 0
    for para in str(text).split("\n"):
        if not para:
            n += 1
            continue
        cur = ""
        for ch in para:
            if font.getlength(cur + ch) > max_w_px and cur:
                n += 1
                cur = ch
            else:
                cur += ch
        n += 1
    return n


def _data_uri_imgs_h(urls, tw):
    """字段照片（data URI）按卡片可用宽度估算打印高度之和（mm）。"""
    total = 0.0
    for u in (urls or []):
        if not isinstance(u, str) or "," not in u:
            continue
        try:
            import base64 as _b64
            import io as _io
            from PIL import Image as _PILImage
            im = _PILImage.open(_io.BytesIO(_b64.b64decode(u.split(",", 1)[1])))
            w, h = im.size
            if w > 0:
                total += min(195.0, tw * h / float(w)) + 3.0
        except BaseException:
            pass
    return total


# ---------- 排版 ----------
class Layout:
    def __init__(self, bind_mm=20, mode="remind", per_page=0):
        self.bind = bind_mm
        self.mode = mode
        self.per_page = per_page or 0
        # 页边距（mm）
        self.ml = bind_mm
        self.mr = 10.0
        self.mt = 10.0
        self.mb = 9.0
        self.content_w = A4_W - self.ml - self.mr
        self.card_pad = 3.0
        self.text_w = self.content_w - self.card_pad * 2 - 2
        # 字号（px）
        self.q_px = 14
        self.meta_px = 12
        # 行高（mm）
        self.q_lh = 5.6
        self.meta_lh = 4.6
        self.no_h = 6.2
        self.card_gap = 2.5
        # 页眉 / 页脚
        self.top_h = 8.0
        self.foot_h = 6.0
        self.font_scale = 1.0
        self.avail_h = A4_H - self.mt - self.mb - self.top_h - self.foot_h
        # 栅格（mm）：吸附步长
        self.grid = 2.5

    # ---------- 文本 ----------
    def _lines_for(self, text, px, width_mm):
        f = _font(px, False)
        return measure_lines(text, f, max(10.0, width_mm) * MM2PX)

    def _ctext_w(self, width_mm):
        """块内可用于文字的宽度。"""
        return width_mm - self.card_pad * 2 - 2

    # ---------- 尺寸 ----------
    def block_w(self, e):
        cw = e.get("block_w")
        try:
            v = float(cw)
            if v >= 20:
                return min(v, self.content_w)
        except BaseException:
            pass
        if e.get("wide") == "half":
            return (self.content_w - self.card_gap) / 2.0
        return self.content_w

    def content_h(self, e, width_mm=None):
        """按内容估算高度（mm），不含卡片内边距。"""
        tw = self._ctext_w(width_mm if width_mm else self.content_w)
        h = self.no_h
        _ttl = title_of(e)
        _imgs_all = list(e.get("_img_urls") or []) + list((e.get("_field_img_urls") or {}).get("original") or [])
        _figs = e.get("figs") or []
        _has_txt = bool(_ttl.strip()) and _ttl.strip() != "（未填题干）"
        if not (_ttl.strip() == "（未填题干）" and (_imgs_all or _figs)):
            h += self._lines_for(_ttl, self.q_px, tw) * self.q_lh
        for _fg in _figs:
            _svg = _fg.get("svg") if isinstance(_fg, dict) else str(_fg)
            _ar = 320.0 / 420.0
            try:
                import re as _re2
                _mm = _re2.search(r"viewBox\s*=\s*[\"']\s*([0-9.]+)[ ,]+([0-9.]+)[ ,]+([0-9.]+)[ ,]+([0-9.]+)", _svg or "")
                if _mm and float(_mm.group(3)) > 0:
                    _ar = float(_mm.group(4)) / float(_mm.group(3))
            except BaseException:
                pass
            h += min(72.0, tw * _ar) + 3.0
        _show_photo = bool(e.get("show_photo")) or (not _has_txt and not _figs)
        if _show_photo and (e.get("images") or _imgs_all):
            _ih_sum = 0.0
            _ok = False
            try:
                import base64 as _b64
                import io as _io
                from PIL import Image as _PILImage
                _urls = list(e.get("_img_urls") or [])[:2] + list((e.get("_field_img_urls") or {}).get("original") or [])[:2]
                for _u in _urls:
                    if "," in _u:
                        _im = _PILImage.open(_io.BytesIO(_b64.b64decode(_u.split(",", 1)[1])))
                        _w, _hh = _im.size
                        if _w > 0:
                            _ih_sum += min(195.0, tw * _hh / float(_w)) + 3.0
                            _ok = True
            except BaseException:
                _ok = False
            h += _ih_sum if _ok else 62.0
        hide = set(e.get("hide") or [])
        if self.mode in ("remind", "answer"):
            for key, lab in (("mistake", "错因"), ("idea", "我的理解"), ("answer", "答案")):
                if self.mode == "remind" and key == "answer":
                    continue
                if key in hide:
                    continue
                v = e.get(key)
                _vimgs = ((e.get("_field_img_urls") or {}).get(key) or [])[:2]
                if (v and str(v).strip()) or _vimgs:
                    # 小标题一行 + 间距 + 正文行数（只挂照片、没写字时也要撑出标题+照片）
                    h += 1.6 + self.meta_lh
                    if v and str(v).strip():
                        h += self._lines_for(str(v), self.meta_px, tw) * self.meta_lh
                    # 这一栏挂的照片（如把“我的作答”字迹挂在「我的理解」）
                    h += _data_uri_imgs_h(_vimgs, tw)
        fh = e.get("field_h") or {}
        if isinstance(fh, dict):
            for key in ("misstake", "mistake", "idea", "answer"):
                try:
                    v = float(fh.get(key) or 0)
                    if v > 0:
                        h += max(0.0, v - self.meta_lh * 1.5)
                except BaseException:
                    pass
        if self.mode == "question":
            try:
                bh = float((fh or {}).get("blank") or 0) if isinstance(fh, dict) else 0
            except BaseException:
                bh = 0
            h += bh if bh > 0 else 55.0
        elif isinstance(fh, dict):
            # 完整版/精简版也支持「草稿留白」：填多少 mm 就在卡片末尾留多少空白
            try:
                bh2 = float(fh.get("blank") or 0)
            except BaseException:
                bh2 = 0
            if bh2 > 0:
                h += bh2
        return (h + 2.0) * self.font_scale

    def block_h(self, e, width_mm=None):
        """最终高度：用户拖过就用拖的，否则按内容 + 内边距。"""
        need = self.content_h(e, width_mm) + self.card_pad * 2 + 1.0
        try:
            v = float(e.get("block_h") or 0)
            if v >= 15:
                # 拖的高度不能小于内容所需，否则会被裁掉
                return min(max(v, need), self.avail_h)
        except BaseException:
            pass
        return need

    # ---------- 拼图式排版 ----------
    def pack(self, errors):
        """每页 N 题时自动缩放字号，直到能排满；再撑满页面。"""
        if not self.per_page:
            return self._pack_once(errors)
        base = self.font_scale
        chosen = None
        for fs in (1.0, 0.96, 0.92, 0.88, 0.84, 0.8, 0.76, 0.72, 0.68, 0.64, 0.6):
            self.font_scale = fs
            pages = self._pack_once(errors)
            if not pages:
                chosen = pages
                break
            ok = all(len(pg) == self.per_page for pg in pages[:-1])
            if ok and len(pages[-1]) <= self.per_page:
                chosen = pages
                break
        if chosen is None:
            self.font_scale = base
            chosen = self._pack_once(errors)
        self._stretch(chosen)
        return chosen

    def _stretch(self, pages):
        """撑满页面：瀑布按列、行式按行；末页不满或手动调过则保持。"""
        H, G = self.avail_h, self.card_gap
        total_pages = len(pages)
        for pidx, pg in enumerate(pages):
            if not pg:
                continue
            if any(b["e"].get("block_h") or b["e"].get("card_h") for b in pg):
                continue
            if self.per_page and pidx == total_pages - 1 and len(pg) < self.per_page:
                continue
            # 按 x 判断是否瀑布（只有两列 x 值）
            xs = sorted(set(round(b["x"], 1) for b in pg))
            two_col = len(xs) <= 2 and all(
                abs(b["w"] - (self.content_w - self.card_gap) / 2.0) <= 1.5 for b in pg)
            if two_col:
                for xv in xs:
                    blocks = sorted([b for b in pg if round(b["x"], 1) == xv], key=lambda b: b["y"])
                    used = blocks[-1]["y"] + blocks[-1]["h"]
                    free = H - used
                    if free <= 1.0:
                        continue
                    add = free / len(blocks)
                    y = blocks[0]["y"]
                    for b in blocks:
                        b["h"] += add
                        b["y"] = y
                        y += b["h"] + G
            else:
                ys = sorted(set(round(b["y"], 1) for b in pg))
                groups = [[b for b in pg if round(b["y"], 1) == ry] for ry in ys]
                heights = [max(b["h"] for b in grp) for grp in groups]
                used = sum(heights) + G * (len(groups) - 1)
                free = H - used
                if free > 1.0:
                    add = free / len(groups)
                    heights = [hh + add for hh in heights]
                y = 0.0
                for grp, hh in zip(groups, heights):
                    for b in grp:
                        b["y"] = y
                        b["h"] = hh
                    y += hh + G

    def _pack_once(self, errors):
        """半宽卡片 → 双列瀑布流；其它（全宽/三分/混排）→ 行式流。"""
        W, g = self.content_w, self.card_gap
        half_w = (W - g) / 2.0
        widths = [self.block_w(e) for e in errors]
        all_half = bool(widths) and all(abs(w - half_w) <= 1.5 for w in widths)
        if all_half:
            return self._pack_columns(errors)
        return self._pack_rows(errors)

    def _pack_columns(self, errors):
        pages, page = [], []
        W, H, g = self.content_w, self.avail_h, self.card_gap
        col = [0.0, 0.0]
        cnt = 0

        def new_page():
            nonlocal page, col, cnt
            if page:
                pages.append(page)
            page = []
            col = [0.0, 0.0]
            cnt = 0

        for e in errors:
            bw = self.block_w(e)
            bh = self.block_h(e, bw)
            if self.per_page and cnt >= self.per_page:
                new_page()
            ci = 0 if col[0] <= col[1] + 0.01 else 1
            y = col[ci]
            if y + bh > H + 0.01:
                ci2 = 1 - ci
                if col[ci2] + bh <= H + 0.01:
                    ci = ci2
                    y = col[ci]
                else:
                    new_page()
                    ci = 0
                    y = 0.0
            x = 0.0 if ci == 0 else bw + g
            page.append({"e": e, "x": x, "y": y, "w": bw, "h": bh})
            col[ci] = y + bh + g
            cnt += 1
        if page:
            pages.append(page)
        return pages or [[]]

    def _pack_rows(self, errors):
        """行式流：按宽度并排，放不下换行/换页。"""
        pages, page = [], []
        x = 0.0
        y = 0.0
        row_h = 0.0
        W, H, g = self.content_w, self.avail_h, self.card_gap
        cnt = 0

        def new_page():
            nonlocal page, x, y, row_h, cnt
            if page:
                pages.append(page)
            page = []
            x = 0.0
            y = 0.0
            row_h = 0.0
            cnt = 0

        for e in errors:
            bw = self.block_w(e)
            bh = self.block_h(e, bw)
            if self.per_page and cnt >= self.per_page:
                new_page()
            if x > 0 and x + bw > W + 0.01:
                x = 0.0
                y += row_h + g
                row_h = 0.0
            if y + bh > H + 0.01:
                new_page()
            page.append({"e": e, "x": x, "y": y, "w": bw, "h": bh})
            cnt += 1
            x += bw + g
            row_h = max(row_h, bh)
            if abs(x - (W + g)) < 0.01:
                x = 0.0
                y += row_h + g
                row_h = 0.0
        if page:
            pages.append(page)
        return pages or [[]]

    def pages(self, errors):
        """兼容旧接口：返回 [[err,...], ...]"""
        return [[b["e"] for b in pg] for pg in self.pack(errors)]


def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _fmt_multiline(s):
    return "<br>".join(esc(x) for x in str(s).split("\n"))


CSS = """
@page { size: A4; margin: 0; }
* { box-sizing: border-box; }
html, body { margin:0; padding:0; }
body { font-family: "Microsoft YaHei", "SimSun", sans-serif; color:#000; }
.page {
  width: 210mm; height: 297mm; position: relative;
  page-break-after: always; overflow: hidden;
  padding: %(mt)smm %(mr)smm %(mb)smm %(ml)smm;
}
.page:last-child { page-break-after: auto; }
.head { display:flex; justify-content:space-between; align-items:flex-end;
        border-bottom: 0.4mm solid #999; padding-bottom:1.5mm; margin-bottom:3mm;
        font-size:9pt; color:#444; }
.head b { font-size:13pt; color:#000; }
.card { position:absolute; border:0.35mm solid #999; border-radius:2.5mm;
        padding:%(pad)smm; overflow:hidden; background:#fff; }
.card.has-printed { background:#f2f3f5; }
.body.cols2 { column-count:2; column-gap:5mm; }
.card .no { color:#a33; font-weight:bold; font-size:calc(11pt * var(--fs,1)); }
.card .qimg { max-width: calc(100%% * var(--fs,1)); max-height: calc(195mm * var(--fs,1)); display: block; margin: 1.5mm 0; border-radius: 1mm; }
.card .fig { margin: 1.5mm 0 2mm; text-align: center; }
.card .fig svg { display: block; margin: 0 auto; width: calc(100%% * var(--fs,1)); height: auto; max-height: calc(72mm * var(--fs,1)); }
.q { font-size:10.5pt; line-height:1.55; margin-top:1mm; }
.card .sec { font-size:calc(9pt * var(--fs,1)); color:#555; margin-top:1.6mm; }
.card .val { font-size:calc(9pt * var(--fs,1)); line-height:1.5; color:#000; }
.card .blank { border:0.3mm dashed #ccc; height:%(blank)smm; border-radius:2mm; margin-top:2mm; }
.foot { position:absolute; bottom:9mm; left:%(ml)smm; right:%(mr)smm;
        display:grid; grid-template-columns:1fr auto 1fr; align-items:center;
        font-size:8pt; color:#777; }
.foot .fl { text-align:left; }
.foot .fc { text-align:center; font-weight:600; color:#555; }
.foot .fr { text-align:right; }
.dm { position:absolute; font-size:6.5pt; color:#777; }
.dm b { color:#000; }
.dm-tl { left:9mm; top:9mm; }
.dm-tc { left:50%%; top:9mm; transform:translateX(-50%%); }
.dm-bl { left:9mm; bottom:20mm; }
.dm-br { right:%(mr)smm; bottom:18mm; }
.db { color:#000; font-weight:800; font-size:8.5pt; text-align:center; line-height:1.2;
      border:0.5mm solid #000; border-radius:1mm; padding:0.8mm 1.6mm; }
.sendbar { position:absolute; left:50%%; transform:translateX(-50%%); bottom:14mm;
           width:52mm; height:2mm; background:#000; border-radius:0.6mm; }
.corner { position:absolute; right:%(mr)smm; top:2.2mm; border:0.35mm solid #999;
          border-radius:1.4mm; padding:0.5mm 2.2mm; font-size:8.5pt; font-weight:bold;
          color:#333; letter-spacing:0.5mm; }
.wm { position:absolute; left:50%%; top:50%%; transform:translate(-50%%,-50%%) rotate(-17deg);
      font-size:66pt; font-weight:bold; color:rgba(0,0,0,0.045); white-space:nowrap;
      letter-spacing:4mm; }
.gripB { position:absolute; left:0; right:0; bottom:0; height:5mm; cursor:ns-resize; z-index:8;
        background:linear-gradient(180deg,rgba(122,162,247,0),rgba(122,162,247,.45)); }
.gripR { position:absolute; top:0; bottom:0; right:0; width:5mm; cursor:ew-resize; z-index:8;
        background:linear-gradient(90deg,rgba(122,162,247,0),rgba(122,162,247,.45)); }
.ptag { position:absolute; left:2mm; top:1.2mm; z-index:9; font-size:7.5pt; font-weight:700;
        color:#fff; background:#8a8f99; border-radius:1mm; padding:0.4mm 1.6mm; }
.gline { position:absolute; z-index:50; pointer-events:none; }
.gline-h { height:0; border-top:0.5mm dashed #1781FF; }
.gline-v { width:0; border-left:0.5mm dashed #1781FF; }
.gtip { position:absolute; z-index:51; pointer-events:none; background:#1781FF; color:#fff;
        font-size:10pt; padding:1mm 2mm; border-radius:1mm; white-space:nowrap; }
"""


def _block_html(e, mode, lay, left, top, wmm, hmm, interactive):
    hide = set(e.get("hide") or [])
    tw = lay._ctext_w(wmm)
    parts = []
    label = e.get("code") or ("%03d" % eno(e, 0))
    parts.append("<div class='no'>%s <span style='color:#666;font-weight:normal;font-size:8.5pt'>%s</span></div>"
                 % (esc(label), esc(e.get("subject") or "")))
    _ttl = title_of(e)
    _imgs0 = list(e.get("_img_urls") or []) + list((e.get("_field_img_urls") or {}).get("original") or [])
    _figs = e.get("figs") or []
    _has_txt = bool(_ttl.strip()) and _ttl.strip() != "（未填题干）"
    if _has_txt:
        parts.append("<div class='q'>%s</div>" % _fmt_multiline(_ttl))
    for _fg in _figs:
        _svg = _fg.get("svg") if isinstance(_fg, dict) else str(_fg)
        if _svg and "<svg" in _svg:
            parts.append("<div class='fig'>%s</div>" % _svg)
    _show_photo = bool(e.get("show_photo")) or (not _has_txt and not _figs)
    if _show_photo:
        for u in (e.get("_img_urls") or [])[:2]:
            parts.append("<img class='qimg' src='%s'>" % u)
        for u in ((e.get("_field_img_urls") or {}).get("original") or [])[:2]:
            parts.append("<img class='qimg' src='%s'>" % u)
    _fimg = e.get("_field_img_urls") or {}
    fh = e.get("field_h") or {}
    if not isinstance(fh, dict):
        fh = {}

    def _h(key, default=0.0):
        try:
            v = float(fh.get(key) or 0)
            return v if v > 0 else default
        except BaseException:
            return default

    if mode in ("remind", "answer"):
        for key, lab in (("mistake", "错因"), ("idea", "我的理解"), ("answer", "答案")):
            if mode == "remind" and key == "answer":
                continue
            if key in hide:
                continue
            v = e.get(key)
            _vimgs = (_fimg.get(key) or [])[:2]
            if (v and str(v).strip()) or _vimgs:
                parts.append("<div class='sec'>【%s】</div>" % lab)
                if v and str(v).strip():
                    hh = _h(key)
                    st = (" style='min-height:%.1fmm'" % hh) if hh else ""
                    parts.append("<div class='val'%s>%s</div>" % (st, _fmt_multiline(v)))
                for u in _vimgs:
                    parts.append("<img class='qimg' src='%s'>" % u)
    if mode == "question":
        bh = _h("blank", 0.0)
        st = (" style='height:%.1fmm;min-height:%.1fmm'" % (max(bh, 15), max(bh, 15))) if bh else ""
        parts.append("<div class='blank'%s></div>" % st)
    elif _h("blank", 0.0) > 0:
        # 完整版/精简版：填了「草稿留白」就在卡片末尾留一块可写字的空白
        bh = max(_h("blank", 0.0), 10.0)
        parts.append("<div class='blank' style='height:calc(%.1fmm * var(--fs,1));"
                     "min-height:calc(%.1fmm * var(--fs,1))'></div>" % (bh, bh))
    cols = e.get("cols")
    inner_cls = "body"
    style = ""
    if cols == 2:
        inner_cls = "body cols2"
    extra = ""
    if interactive:
        extra = ("<div class='grip gripB' title='拖动调高'></div>"
                 "<div class='grip gripR' title='拖动调宽'></div>")
        if e.get("printed"):
            extra += "<div class='ptag'>已打印</div>"
    try:
        _minh = lay.content_h(e, wmm) + lay.card_pad * 2 + 1.0
    except BaseException:
        _minh = 15.0
    _cls = "card has-printed" if (interactive and e.get("printed")) else "card"
    return ("<div class='%s' data-eid='%s' data-min='%.1f' style='left:%.1fmm;top:%.1fmm;width:%.1fmm;height:%.1fmm'>"
            "<div class='%s'>%s</div>%s</div>"
            % (_cls, esc(str(e.get("_eid") or "")), _minh, left, top, wmm, hmm,
               inner_cls, "".join(parts), extra))


def build_html(errors, title, mode, per_page, lay, doc_title, interactive=False,
               parity=None, even_reverse=True, page_code=None):
    groups = []
    seen = {}
    for e in errors:
        subj = (e.get("subject") or "未分类").strip() or "未分类"
        if subj not in seen:
            seen[subj] = []
            groups.append((subj, seen[subj]))
        seen[subj].append(e)

    css = CSS % {
        "mt": lay.mt, "mr": lay.mr, "mb": lay.mb, "ml": lay.ml,
        "pad": lay.card_pad, "gap": lay.card_gap, "blank": 50,
    }
    if interactive:
        css += """
        html, body { background:#e8ebf1; }
        body { padding:10mm 0 14mm; }
        .page { margin:0 auto 12mm; background:#fff;
                outline:0.5mm solid #7f8794; outline-offset:0;
                box-shadow:0 1.5mm 6mm rgba(0,0,0,.18); }
        .pguide { position:absolute; border:0.3mm dashed #b9c0cc; pointer-events:none; }
        .psize { position:absolute; right:2.5mm; bottom:1.6mm; font-size:7pt; color:#8a93a3; }
        .pgap { position:absolute; font-size:6.5pt; color:#aab1bd; }
        """
    out = ["<!doctype html><html><head><meta charset='utf-8'>",
           "<style>%s</style></head><body data-cw='%.1f'>" % (css, lay.content_w)]
    mode_name = {"remind": "提醒卡", "answer": "答案版", "question": "题目版"}.get(mode, "错题卡")

    # 先收集所有页（用于判断物理页码奇偶）
    all_pages = []
    for subj, rows in groups:
        pages = lay.pack(rows)
        total = len(pages)
        for pi, blocks in enumerate(pages, 1):
            all_pages.append((subj, pi, total, blocks))

    if parity == "odd":
        all_pages = [p for i, p in enumerate(all_pages) if i % 2 == 0]
    elif parity == "even":
        all_pages = [p for i, p in enumerate(all_pages) if i % 2 == 1]
        if even_reverse:
            all_pages = list(reversed(all_pages))

    for _phys, (subj, pi, total, blocks) in enumerate(all_pages, 1):
        if True:
            out.append("<div class='page' style='--fs:%.2f' data-avail='%.1f' data-gap='%.1f'>"
                       % (lay.font_scale, lay.avail_h, lay.card_gap))
            if interactive:
                out.append("<div class='pguide' style='left:%.1fmm;top:%.1fmm;right:%.1fmm;bottom:%.1fmm'></div>"
                           % (lay.ml, lay.mt, lay.mr, lay.mb))
                out.append("<div class='psize'>A4 %d × %d mm</div>" % (210, 297))
            _clab = esc(subj) + ((" · " + esc(page_code)) if page_code else "")
            out.append("<div class='corner'>%s</div>" % _clab)
            out.append("<div class='wm'>%s</div>" % esc(subj))
            if parity in ("odd", "even"):
                side = "正" if parity == "odd" else "反"
                stack = "小号在上" if parity == "odd" else "大号在上"
                out.append(
                    "<div class='dm dm-tl'>此面 <b>%s</b> · 总第 %d 页</div>" % (side, _phys))
                out.append("<div class='dm dm-tc'>叠放：%s</div>" % stack)
                out.append("<div class='dm dm-bl'>长边翻面</div>")
                out.append("<div class='dm dm-br db'>↓ 头朝下<br>这一边先送</div>")
                out.append("<div class='sendbar'></div>")
            _rlab = ("第 " + esc(page_code) + " 页") if page_code else ("第 %d / %d 页" % (pi, total))
            out.append("<div class='head'><b>%s · %s</b><span>%s</span></div>"
                       % (esc(subj), mode_name, _rlab))
            for b in blocks:
                out.append(_block_html(b["e"], mode, lay, lay.ml + b["x"],
                                       lay.mt + lay.top_h + b["y"],
                                       b["w"], b["h"], interactive))
            _flab = (esc(page_code) + " · " + esc(subj) + " · " + mode_name) if page_code else (esc(subj) + " · " + mode_name)
            _flab2 = (esc(page_code) + " · 第 1 页") if page_code else ("第 %d / %d 页 · 总第 %d 页" % (pi, total, _phys))
            out.append("<div class='foot'><span class='fl'>%s</span>"
                       "<span class='fc'>%s</span>"
                       "<span class='fr'></span></div>"
                       % (_flab, _flab2))
            out.append("</div>")
    if not groups:
        out.append("<div class='page'><div class='head'><b>%s</b></div>"
                   "<p style='color:#888'>没有符合条件的错题</p></div>" % esc(doc_title))
    if interactive:
        out.append(SCRIPT)
    out.append("</body></html>")
    return "".join(out)


SCRIPT = """
<script>
(function(){
  var SCALE = 210.0 / 794.0;
  var CW = parseFloat(document.body.dataset.cw || '170');
  function snap(v, step){ return Math.round(v / step) * step; }
  function snapW(w){
    if (Math.abs(w - CW) < 7) return CW;
    if (Math.abs(w - CW / 2) < 6) return (CW - 2.5) / 2;
    if (Math.abs(w - CW / 3) < 6) return (CW - 5) / 3;
    return snap(w, 2.5);
  }
  // 参考线
  var gH = document.createElement('div'), gV = document.createElement('div'), tip = document.createElement('div');
  tip.style.position = 'fixed';
  tip.style.zIndex = '9999';
  gH.className = 'gline gline-h'; gV.className = 'gline gline-v'; tip.className = 'gtip';
  [gH, gV, tip].forEach(function(x){ x.style.display = 'none'; document.body.appendChild(x); });
  function hideGuides(){ gH.style.display = 'none'; gV.style.display = 'none'; tip.style.display = 'none'; }

  function save(card, w, h){
    if (!card.dataset.eid) return;
    fetch('/api/block', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ id: card.dataset.eid,
                             w: Math.round(w * 10) / 10,
                             h: Math.round(h * 10) / 10 })
    }).then(function(){
      try { parent.postMessage('cuoti-refresh', '*'); } catch(e){}
    });
  }

  document.querySelectorAll('.card[data-eid]').forEach(function(card){
    var gB = card.querySelector('.gripB'), gR = card.querySelector('.gripR');
    var mode = null, sy = 0, sx = 0, sh = 0, sw = 0, nh = 0, nw = 0;
    var r0 = null;
    if (gB) gB.addEventListener('mousedown', function(e){
      mode = 'h'; sy = e.clientY; sh = card.offsetHeight * SCALE;
      r0 = card.getBoundingClientRect();
      nh = sh;
      gH.style.display = 'block'; tip.style.display = 'block';
      e.preventDefault();
    });
    if (gR) gR.addEventListener('mousedown', function(e){
      mode = 'w'; sx = e.clientX; sw = card.offsetWidth * SCALE;
      r0 = card.getBoundingClientRect();
      nw = sw;
      gV.style.display = 'block'; tip.style.display = 'block';
      e.preventDefault();
    });
    window.addEventListener('mousemove', function(e){
      if (!mode || !r0) return;
      if (mode === 'h') {
        nh = Math.max(15, snap(sh + (e.clientY - sy) * SCALE, 2.5));
        var pgEl = card.closest('.page');
        if (pgEl && pgEl.dataset.avail) {
          var availM = parseFloat(pgEl.dataset.avail);
          var gapM = parseFloat(pgEl.dataset.gap || '2.5');
          var all = Array.prototype.slice.call(pgEl.querySelectorAll('.card'));
          // 只取同一列（left 相同）的卡片，按 top 排序
          var myL = Math.round(card.offsetLeft);
          var col = all.filter(function(c){ return Math.abs(Math.round(c.offsetLeft) - myL) < 2; })
                       .sort(function(a,b){ return a.offsetTop - b.offsetTop; });
          var idx = col.indexOf(card);
          var above = col.slice(0, idx), below = col.slice(idx + 1);
          var minOf = function(c){ return parseFloat(c.getAttribute('data-min') || '15'); };
          var aboveSum = above.reduce(function(a,c){ return a + c.offsetHeight * SCALE; }, 0);
          var belowMin = below.reduce(function(a,c){ return a + minOf(c); }, 0);
          var gapsCol = Math.max(0, col.length - 1) * gapM;
          var maxH = availM - gapsCol - aboveSum - belowMin;
          if (nh > maxH) { nh = Math.max(15, Math.floor(maxH / 2.5) * 2.5); window.__capped = true; }
          else { window.__capped = false; }
          // 下面同列卡片按比例缩放，填满本列剩余
          var free = availM - gapsCol - aboveSum - nh;
          var belowCur = below.reduce(function(a,c){ return a + c.offsetHeight * SCALE; }, 0);
          below.forEach(function(c){
            var mn = minOf(c);
            var cur = c.offsetHeight * SCALE;
            var h2 = belowCur > 1 ? cur * free / belowCur : free / Math.max(1, below.length);
            h2 = Math.max(mn, Math.round(h2 / 0.5) * 0.5);
            c.dataset.flexh = h2.toFixed(1);
          });
          // 重排本列 top + 高度
          var y = parseFloat(col[0].style.top) || 18;
          col.forEach(function(c, i){
            var hh;
            if (i < idx) hh = c.offsetHeight * SCALE;
            else if (i === idx) hh = nh;
            else hh = parseFloat(c.dataset.flexh || '15');
            c.style.top = y.toFixed(1) + 'mm';
            c.style.height = hh.toFixed(1) + 'mm';
            y += hh + gapM;
          });
        }
        var bottom = r0.top + nh / SCALE;
        gH.style.left = r0.left + 'px';
        gH.style.width = r0.width + 'px';
        gH.style.top = bottom + 'px';
        var pgEl = card.closest('.page');
        var cnt = pgEl ? pgEl.querySelectorAll('.card').length : 1;
        tip.textContent = '高 ' + nh.toFixed(1) + ' mm · 本页 ' + cnt + ' 题' + (window.__capped ? ' · 本页已满' : '');
        tip.style.left = (e.clientX + 16) + 'px';
        tip.style.top = (e.clientY + 16) + 'px';
      } else {
        nw = Math.max(35, snapW(sw + (e.clientX - sx) * SCALE));
        var right = r0.left + nw / SCALE;
        gV.style.top = r0.top + 'px';
        gV.style.height = r0.height + 'px';
        gV.style.left = right + 'px';
        tip.textContent = '宽 ' + nw.toFixed(1) + ' mm';
        tip.style.left = (e.clientX + 16) + 'px';
        tip.style.top = (e.clientY + 16) + 'px';
      }
    });
    window.addEventListener('mouseup', function(){
      if (!mode) return;
      var m = mode; mode = null;
      hideGuides();
      if (m === 'h') {
        var pgEl2 = card.closest('.page');
        var items = [{ id: card.dataset.eid, h: Math.round(nh * 10) / 10 }];
        if (pgEl2) {
          pgEl2.querySelectorAll('.card').forEach(function(c){
            if (c !== card && c.dataset.flexh) {
              items.push({ id: c.dataset.eid, h: Math.round(parseFloat(c.dataset.flexh) * 10) / 10 });
              delete c.dataset.flexh;
            }
          });
        }
        fetch('/api/block/batch', {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ items: items })
        }).then(function(){ try { parent.postMessage('cuoti-refresh', '*'); } catch(e){} });
      } else {
        save(card, nw, card.offsetHeight * SCALE);
      }
    });
  });
})();
</script>
"""


def find_edge():
    for p in EDGE_LIST:
        if os.path.exists(p):
            return p
    raise RuntimeError("找不到 Edge，无法渲染 PDF")


def html_to_pdf(html, pdf_path):
    d = tempfile.mkdtemp(prefix="cuoti_html_")
    hp = os.path.join(d, "out.html")
    with io.open(hp, "w", encoding="utf-8") as f:
        f.write(html)
    url = "file:///" + hp.replace("\\", "/")
    edge = find_edge()
    cmd = [edge, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
           "--run-all-compositor-stages-before-draw",
           "--virtual-time-budget=8000",
           "--print-to-pdf=%s" % os.path.abspath(pdf_path), url]
    subprocess.run(cmd, timeout=180, check=False)
    if not os.path.exists(pdf_path):
        raise RuntimeError("PDF 生成失败（Edge 没输出文件）")


def export_docx(errors, title, mode, out_path):
    try:
        from docx import Document
        from docx.shared import Pt, Cm
        from docx.enum.text import WD_ALIGN_PARAGRAPH
    except BaseException as e:
        raise RuntimeError("缺少 python-docx：%s" % e)

    doc = Document()
    sec = doc.sections[0]
    sec.page_width = Cm(21)
    sec.page_height = Cm(29.7)
    sec.left_margin = Cm(2.0)
    sec.right_margin = Cm(1.0)
    sec.top_margin = Cm(1.2)
    sec.bottom_margin = Cm(1.2)

    # 按学科分组，各自从新的一页开始
    groups = []
    seen = {}
    for e in errors:
        subj = (e.get("subject") or "未分类").strip() or "未分类"
        if subj not in seen:
            seen[subj] = []
            groups.append((subj, seen[subj]))
        seen[subj].append(e)

    mode_name = {"remind": "提醒卡", "answer": "答案版", "question": "题目版"}.get(mode, "错题卡")

    for gi, (subj, rows) in enumerate(groups):
        if gi > 0:
            doc.add_page_break()
        h = doc.add_paragraph()
        h.alignment = WD_ALIGN_PARAGRAPH.LEFT
        hr = h.add_run("%s · %s" % (subj, mode_name))
        hr.bold = True
        hr.font.size = Pt(15)

        for i, e in enumerate(rows, 1):
            p = doc.add_paragraph()
            code = e.get("code") or ("%03d" % eno(e, i))
            r = p.add_run(code)
            r.bold = True
            r.font.size = Pt(12)
            r.font.color.rgb = None
            r2 = p.add_run("  " + (e.get("subject") or ""))
            r2.font.size = Pt(8.5)

            p = doc.add_paragraph(title_of(e))
            p.paragraph_format.line_spacing = 1.45
            for run in p.runs:
                run.font.size = Pt(11)

            hide = set(e.get("hide") or [])
            if mode in ("remind", "answer"):
                for lab, key in (("错因", "mistake"), ("我的理解", "idea"), ("答案", "answer")):
                    if mode == "remind" and key == "answer":
                        continue
                    if key in hide:
                        continue
                    v = e.get(key)
                    if not (v and str(v).strip()):
                        continue
                    lp = doc.add_paragraph()
                    lr = lp.add_run("【%s】" % lab)
                    lr.font.size = Pt(8.5)
                    for line in str(v).split("\n"):
                        vp = doc.add_paragraph(line)
                        for run in vp.runs:
                            run.font.size = Pt(9.5)

            if mode == "question":
                for _ in range(5):
                    doc.add_paragraph("")

            doc.add_paragraph("—" * 28)

    doc.save(out_path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip")
    ap.add_argument("--dir")
    ap.add_argument("--subject", default="全部")
    ap.add_argument("--mode", default="remind", choices=["remind", "answer", "question"])
    ap.add_argument("--per-page", type=int, default=0, help="每页题数 1/2/3/4/6；0=自动填满")
    ap.add_argument("--format", default="pdf", choices=["pdf", "docx", "both"])
    ap.add_argument("--out", default="错题卡")
    ap.add_argument("--bind", type=float, default=20.0)
    a = ap.parse_args()

    src = a.zip or a.dir
    if not src:
        print("需要 --zip 或 --dir")
        return 2
    errs, base = load_errors(src)
    if a.subject and a.subject != "全部":
        errs = [e for e in errs if e.get("subject") == a.subject]
    errs.sort(key=lambda e: e.get("timestamp") or 0)
    if not errs:
        print("没有错题")
        return 1

    title = "错题卡"
    doc_title = "%s · %s" % (a.subject, {"remind": "提醒卡", "answer": "答案版", "question": "题目版"}[a.mode])
    lay = Layout(bind_mm=a.bind, mode=a.mode, per_page=a.per_page)
    html = build_html(errs, title, a.mode, a.per_page, lay, doc_title)

    out_base = a.out[:-4] if a.out.lower().endswith((".pdf", ".docx")) else a.out
    made = []
    if a.format in ("pdf", "both"):
        pdf = out_base + ".pdf"
        html_to_pdf(html, pdf)
        made.append(pdf)
    if a.format in ("docx", "both"):
        docx_path = out_base + ".docx"
        export_docx(errs, doc_title, a.mode, docx_path)
        made.append(docx_path)

    print("✅ 共 %d 道题，%d 页" % (len(errs), len(lay.pages(errs))))
    for m in made:
        print("  ->", m)
    return 0


if __name__ == "__main__":
    sys.exit(main())
