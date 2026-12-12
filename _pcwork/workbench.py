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


# ---------- 排版 ----------
class Layout:
    def __init__(self, bind_mm=20, mode="remind", per_page=4):
        self.bind = bind_mm
        self.mode = mode
        self.per_page = per_page
        # 页边距（mm）
        self.ml = bind_mm
        self.mr = 12.0
        self.mt = 12.0
        self.mb = 10.0
        self.content_w = A4_W - self.ml - self.mr
        self.card_pad = 3.0
        self.text_w = self.content_w - self.card_pad * 2 - 2  # 减边框
        # 字号（px）
        self.q_px = 14          # 10.5pt
        self.meta_px = 12       # 9pt
        self.no_px = 16
        # 行高（mm）
        self.q_lh = 5.6
        self.meta_lh = 4.6
        self.no_h = 7.0
        self.card_gap = 3.0
        # 可用高度
        self.top_h = 11.0       # 页眉
        self.foot_h = 7.0
        self.avail_h = A4_H - self.mt - self.mb - self.top_h - self.foot_h

    def _lines(self, text, px, bold=False):
        f = _font(px, bold)
        return measure_lines(text, f, self.text_w * MM2PX)

    def card_height(self, e):
        h = self.card_pad * 2 + self.no_h
        h += self._lines(title_of(e), self.q_px) * self.q_lh
        if self.mode in ("remind", "answer"):
            for val in (e.get("mistake"), e.get("idea"),
                        e.get("answer") if self.mode == "answer" else None):
                if val and str(val).strip():
                    h += self.meta_lh + self._lines(val, self.meta_px) * self.meta_lh + 1.0
        if self.mode == "question":
            h += 70.0          # 留白区
        return h + self.card_gap

    def card_h_for(self, e, n):
        """单题自定义高度优先，否则用整页均分高度。"""
        try:
            v = float(e.get("card_h") or 0)
            if v >= 20:
                return min(v, 250.0)
        except BaseException:
            pass
        return self.card_min_h(n)

    def card_min_h(self, n):
        """一页放 n 张卡时，每张至少多高（mm），用来把页面撑满。"""
        if n <= 0:
            return 0.0
        h = (self.avail_h - (n - 1) * self.card_gap) / n
        return max(20.0, min(h, 150.0))

    def pages(self, errors):
        """返回 [[err,...], ...]"""
        cap = self.avail_h
        if self.per_page and self.per_page > 0:
            # 每页固定题数：按题数切，同时高度不够也切
            out, cur, used = [], [], 0.0
            for e in errors:
                h = self.card_height(e)
                if cur and (len(cur) >= self.per_page or used + h > cap):
                    out.append(cur)
                    cur, used = [], 0.0
                cur.append(e)
                used += h
            if cur:
                out.append(cur)
            return out
        # 自动分页
        out, cur, used = [], [], 0.0
        for e in errors:
            h = self.card_height(e)
            if cur and used + h > cap:
                out.append(cur)
                cur, used = [], 0.0
            cur.append(e)
            used += h
        if cur:
            out.append(cur)
        return out or [[]]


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
.card { border:0.35mm solid #999; border-radius:2.5mm; padding:%(pad)smm;
        margin-bottom:%(gap)smm; overflow:hidden; }
.card .no { color:#a33; font-weight:bold; font-size:11pt; }
.card .qimg { max-width: 100%%; max-height: 88mm; display: block; margin: 1.5mm 0; border-radius: 1mm; }
.q { font-size:10.5pt; line-height:1.55; margin-top:1mm; }
.card .sec { font-size:9pt; color:#555; margin-top:1.6mm; }
.card .val { font-size:9pt; line-height:1.5; color:#000; }
.card .blank { border:0.3mm dashed #ccc; height:%(blank)smm; border-radius:2mm; margin-top:2mm; }
.foot { position:absolute; bottom:3mm; left:%(ml)smm; right:%(mr)smm;
        display:flex; justify-content:space-between; font-size:8pt; color:#777; }
.corner { position:absolute; right:%(mr)smm; top:2.2mm; border:0.35mm solid #999;
          border-radius:1.4mm; padding:0.5mm 2.2mm; font-size:8.5pt; font-weight:bold;
          color:#333; letter-spacing:0.5mm; }
.wm { position:absolute; left:50%%; top:50%%; transform:translate(-50%%,-50%%) rotate(-17deg);
      font-size:66pt; font-weight:bold; color:rgba(0,0,0,0.045); white-space:nowrap;
      letter-spacing:4mm; }
.grip { position:absolute; left:0; right:0; bottom:0; height:5mm; cursor:ns-resize;
        background:linear-gradient(180deg,rgba(122,162,247,0),rgba(122,162,247,.28));
        border-radius:0 0 2.5mm 2.5mm; text-align:center; font-size:7pt; color:#3b5bdb;
        line-height:5mm; user-select:none; }
.card { position:relative; }
"""


def build_html(errors, title, mode, per_page, lay, doc_title, interactive=False):
    # 按学科分组（保持出现顺序）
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
        "pad": lay.card_pad, "gap": lay.card_gap, "blank": 70,
    }
    out = ["<!doctype html><html><head><meta charset='utf-8'>",
           "<style>%s</style></head><body>" % css]

    mode_name = {"remind": "提醒卡", "answer": "答案版", "question": "题目版"}.get(mode, "错题卡")

    for subj, rows in groups:
        pgs = lay.pages(rows)
        total = len(pgs)
        for pi, chunk in enumerate(pgs, 1):
            out.append("<div class='page'>")
            out.append("<div class='corner'>%s</div>" % esc(subj))
            out.append("<div class='wm'>%s</div>" % esc(subj))
            out.append("<div class='head'><b>%s · %s</b><span>第 %d / %d 页</span></div>"
                       % (esc(subj), mode_name, pi, total))
            for e in chunk:
                no = eno(e, 0)
                minh = lay.card_h_for(e, len(chunk))
                eid = str(e.get("_eid") or "")
                out.append("<div class='card' data-eid='%s' style='min-height:%.1fmm'>"
                           % (esc(eid), minh))
                label = e.get("code") or ("%03d" % no)
                out.append("<div class='no'>%s <span style='color:#666;font-weight:normal;font-size:9pt'>%s</span></div>"
                           % (esc(label), esc(e.get("subject") or "")))
                out.append("<div class='q'>%s</div>" % _fmt_multiline(title_of(e)))
                for u in (e.get("_img_urls") or [])[:3]:
                    out.append("<img class='qimg' src='%s'>" % u)
                if mode in ("remind", "answer"):
                    for lab, key in (("错因", "mistake"), ("我的理解", "idea"),
                                     ("答案", "answer")):
                        if mode == "remind" and key == "answer":
                            continue
                        v = e.get(key)
                        if v and str(v).strip():
                            out.append("<div class='sec'>【%s】</div><div class='val'>%s</div>"
                                       % (lab, _fmt_multiline(v)))
                if mode == "question":
                    out.append("<div class='blank'></div>")
                if interactive:
                    out.append("<div class='grip' title='拖动调整这道题的高度'>⇕ 拖动调高</div>")
                out.append("</div>")
            out.append("<div class='foot'><span>%s · %s</span>"
                       "<span>第 %d / %d 页</span></div>"
                       % (esc(subj), mode_name, pi, total))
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
  var SCALE = 210.0 / 794.0;   // px -> mm（A4 宽 794px 对应 210mm）
  document.querySelectorAll('.card[data-eid]').forEach(function(card){
    var grip = card.querySelector('.grip');
    if (!grip) return;
    var drag = false, startY = 0, startH = 0;
    grip.addEventListener('mousedown', function(e){
      drag = true; startY = e.clientY; startH = card.offsetHeight;
      e.preventDefault(); e.stopPropagation();
    });
    window.addEventListener('mousemove', function(e){
      if (!drag) return;
      var h = Math.max(60, startH + (e.clientY - startY));
      card.style.height = h + 'px';
      card.style.minHeight = h + 'px';
    });
    window.addEventListener('mouseup', function(e){
      if (!drag) return;
      drag = false;
      var mm = card.offsetHeight * SCALE;
      if (!card.dataset.eid) return;
      fetch('/api/cardheight', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ id: card.dataset.eid, h: Math.round(mm * 10) / 10 })
      });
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
    sec.left_margin = Cm(2.5)
    sec.right_margin = Cm(1.5)
    sec.top_margin = Cm(1.5)
    sec.bottom_margin = Cm(1.5)

    t = doc.add_paragraph()
    t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = t.add_run(title)
    r.bold = True
    r.font.size = Pt(18)

    for i, e in enumerate(errors, 1):
        p = doc.add_paragraph()
        r = p.add_run("%03d " % eno(e, i))
        r.bold = True
        r.font.size = Pt(13)
        r2 = p.add_run(" " + (e.get("subject") or ""))
        r2.font.size = Pt(9)

        p = doc.add_paragraph(title_of(e))
        p.paragraph_format.line_spacing = 1.4
        for run in p.runs:
            run.font.size = Pt(11)

        if mode in ("remind", "answer"):
            for lab, key in (("错因", "mistake"), ("我的理解", "idea"), ("答案", "answer")):
                if mode == "remind" and key == "answer":
                    continue
                v = e.get(key)
                if not (v and str(v).strip()):
                    continue
                lp = doc.add_paragraph()
                lr = lp.add_run("【%s】" % lab)
                lr.font.size = Pt(9)
                lr.font.color.rgb = None
                for line in str(v).split("\n"):
                    vp = doc.add_paragraph(line)
                    for run in vp.runs:
                        run.font.size = Pt(9.5)
        if mode == "question":
            for _ in range(5):
                doc.add_paragraph("")

        doc.add_paragraph("—" * 30)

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
