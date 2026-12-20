# -*- coding: utf-8 -*-
"""错题卡渲染：装订边 + 省墨 + 自定义排版。

- bind_left_mm：左侧留出打孔/装订的空白（默认 0）
- ink_saver：纯黑字 + 细灰线，不要底色块（省墨、也更清楚）
- render_error_pages：固定每页 N 题
- render_custom_pages：自定义排版（每道题可选 小/中/大，自由排序与取舍）
"""
import io
import os

from PIL import Image, ImageDraw, ImageFont

A4_W, A4_H = 2480, 3508
MARGIN = 110
MM = 300 / 25.4  # 1mm ≈ 11.8px

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyhbd.ttc",
    "/system/fonts/NotoSansCJK-Regular.ttc",
    "/system/fonts/NotoSansSC-Regular.otf",
    "/system/fonts/DroidSansFallbackFull.ttf",
    "/system/fonts/DroidSansFallback.ttf",
]

LAYOUT = {1: (1, 1), 2: (1, 2), 3: (1, 3), 4: (2, 2), 5: (2, 3), 6: (2, 3)}

# 自定义排版的「行高单元」：一页分成 6 个单元；小=1 中=2 大=3
CUSTOM_ROWS = 6
SIZE_UNITS = {"small": 1, "mid": 2, "big": 3}


def _font(size, bold=False):
    cands = FONT_CANDIDATES if not bold else [FONT_CANDIDATES[1], FONT_CANDIDATES[0]] + FONT_CANDIDATES[2:]
    for p in cands:
        try:
            if os.path.exists(p):
                return ImageFont.truetype(p, int(size))
        except Exception:
            continue
    return ImageFont.load_default()


def _wrap(draw, text, font, max_w, max_lines=None):
    lines, cur = [], ""
    for ch in str(text).replace("\r", ""):
        if ch == "\n":
            lines.append(cur)
            cur = ""
            continue
        if draw.textlength(cur + ch, font=font) > max_w and cur:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    if max_lines and len(lines) > max_lines:
        lines = lines[:max_lines]
        if lines:
            lines[-1] = lines[-1][:-1] + "…"
    return lines


def _err_title(e):
    for k in ("original", "question", "title", "q", "content", "text", "stem"):
        v = e.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    tags = [str(x).strip() for x in (e.get("tags") or []) if str(x).strip()]
    return ("（%s）" % tags[0]) if tags else "（未填题干）"


def _first_media(e):
    for k in ("question_media", "original_media", "answer_media", "idea_media"):
        v = e.get(k)
        if isinstance(v, (list, tuple)) and v:
            return str(v[0])
        if isinstance(v, str) and v.strip().startswith("images/"):
            return v.strip()
    return ""


def _paste_bw(img, draw, e, x, y, w, h, data_dir):
    """把错题照片处理成黑白后贴进 (x,y,w,h) 区域。"""
    try:
        from img_prep import clean_for_print
    except BaseException:
        return False
    rel = _first_media(e)
    if not rel:
        return False
    src = rel if os.path.isabs(rel) else os.path.join(data_dir or ".", rel)
    if not os.path.exists(src):
        return False
    out = clean_for_print(src, os.path.join(data_dir or ".", "img_print"))
    if not out:
        return False
    try:
        from PIL import Image as _Img
        pim = _Img.open(out).convert("RGB")
        rw, rh = pim.size
        scale = min(w / rw, h / rh, 1.0)
        nw, nh = max(1, int(rw * scale)), max(1, int(rh * scale))
        pim = pim.resize((nw, nh), _Img.LANCZOS)
        img.paste(pim, (int(x + (w - nw) / 2), int(y + (h - nh) / 2)))
        return True
    except BaseException:
        return False


def _draw_card(d, img, e, x, y, cw, chh, mode, no, fonts, ink_text, ink_line,
               use_images=False, data_dir=None):
    """在 (x,y,cw,chh) 区域画一张错题卡。"""
    f_no, f_q, f_small, f_tiny = fonts["no"], fonts["q"], fonts["small"], fonts["tiny"]

    d.rounded_rectangle([x, y, x + cw, y + chh], radius=18, outline=ink_line, width=3)
    inner_x, inner_w = x + 24, cw - 48
    cur_y = y + 22

    d.text((inner_x, cur_y), f"{no:03d}", font=f_no, fill=(150, 40, 40))
    meta = " ".join(str(v) for v in [e.get("subject") or "",
                                     (e.get("tags") or [""])[0] if e.get("tags") else "",
                                     e.get("mastery") or ""] if v)
    if meta:
        d.text((x + cw - 24, cur_y + 6), meta, font=f_tiny, fill=(120, 120, 120), anchor="ra")
    cur_y += 56

    # 字号按卡片高度 + 题干长度自适应：小卡 + 长题干 → 更小字号，放得下更多
    q_font = f_q
    title_text = _err_title(e)
    if chh < 620:
        q_font = fonts["q_small"] if "q_small" in fonts else f_q
    if chh < 520 and len(title_text) > 60:
        q_font = fonts.get("q_xs", q_font)
    line_h = 56 if q_font == f_q else (46 if q_font == fonts.get("q_small") else 38)
    title_lines = _wrap(d, title_text, q_font, inner_w,
                        max_lines=5 if mode == "answer" else 9)
    for line in title_lines:
        d.text((inner_x, cur_y), line, font=q_font, fill=ink_text)
        cur_y += line_h
    cur_y += 6

    if mode == "answer":
        for label, val in (("错因·卡在哪", e.get("mistake") or ""),
                           ("我的理解", e.get("idea") or ""),
                           ("标准答案", e.get("answer") or "")):
            if not str(val).strip():
                continue
            d.text((inner_x, cur_y), f"【{label}】", font=f_tiny, fill=(80, 80, 80))
            cur_y += 38
            for line in _wrap(d, val, f_small, inner_w, max_lines=5):
                if cur_y > y + chh - 60:
                    break
                d.text((inner_x + 6, cur_y), line, font=f_small, fill=ink_text)
                cur_y += 44
            cur_y += 4
    else:
        box_top = cur_y
        box_bot = y + chh - 40
        if box_bot - box_top > 50:
            d.rounded_rectangle([inner_x, box_top, x + cw - 24, box_bot],
                                radius=8, outline=(210, 210, 210), width=2)
            if use_images:
                _paste_bw(img, d, e, inner_x + 6, box_top + 6,
                          inner_w - 12, max(20, box_bot - box_top - 12), data_dir)


def _fonts_for():
    return {
        "no": _font(38, True),
        "q": _font(42),
        "q_small": _font(34),
        "q_xs": _font(28),
        "small": _font(34),
        "tiny": _font(28),
    }


def _page_header(d, left, title, extra, pi, total_pages, first_no, last_no, bind_left_mm, ink_text, ink_line):
    f_title = _font(52, True)
    f_meta = _font(30)
    d.text((left, 66), f"{title} · {extra}" if extra else title, font=f_title, fill=ink_text)
    d.text((A4_W - MARGIN, 84), f"第 {pi + 1}/{total_pages} 页 · 编号 {first_no:03d}–{last_no:03d}",
           font=f_meta, fill=(110, 110, 110), anchor="ra")
    d.line([(left, 146), (A4_W - MARGIN, 146)], fill=ink_line, width=2)
    if bind_left_mm > 0:
        bx = left - int(6 * MM)
        for yy in range(160, A4_H - 60, 46):
            d.line([(bx, yy), (bx, yy + 18)], fill=(215, 215, 215), width=1)


def _page_footer(d, left, pi, total, font):
    """底部一行：左边按编号搜索提示，右边页码（互不重叠）。"""
    y = A4_H - 60
    d.text((left, y), "改状态：在 App 里按编号搜索 → 改「已解决/待查」",
           font=font, fill=(150, 150, 150))
    d.text((A4_W - MARGIN, y), f"第 {pi + 1} / {total} 页",
           font=font, fill=(110, 110, 110), anchor="ra")


def _e_media(e, keys):
    """收集错题里的图片字段（相对路径原样返回）。"""
    out = []
    for k in keys:
        v = e.get(k) or []
        if isinstance(v, str):
            v = [v]
        for p in v:
            p = str(p or "").strip()
            if p and p not in out:
                out.append(p)
    return out


def render_error_pages(errors, per_page=6, blank=False, mode="question",
                       title="池鱼错题卡", start_no=1, bind_left_mm=0, ink_saver=True,
                       use_images=False, data_dir=None, auto_fill=False):
    """单列竖排：一道题接一道题（题干 + 题图 + 错因 + 我的理解 + 答案 + 各字段图片），
    **按内容量高度、不截断**、自动分页；auto_fill=只排 1 页时自动放大字号填满页面。"""
    if mode == "remind":
        return _render_remind_pages(errors, title=title, start_no=start_no,
                                    bind_left_mm=bind_left_mm, ink_saver=ink_saver,
                                    use_images=use_images, data_dir=data_dir)
    fonts0 = _fonts_for()
    left = MARGIN + int(bind_left_mm * MM)
    right = A4_W - MARGIN
    cw = right - left
    ink_text = (0, 0, 0) if ink_saver else (20, 20, 20)
    ink_line = (170, 170, 170)
    extra = {"answer": "答案版", "question": "题目版"}.get(mode, "")
    items = list(errors) or [{"original": "（还没有错题）"}]
    top = 180
    bottom = A4_H - MARGIN - 70
    usable = bottom - top

    _tmp = Image.new("RGB", (10, 10))
    _md = ImageDraw.Draw(_tmp)

    def _fonts_scaled(sc):
        if abs(sc - 1.0) < 0.01:
            return fonts0
        f = _fonts_for()
        return {"no": _font(int(38 * sc), True), "q": _font(int(42 * sc)),
                "q_small": _font(int(34 * sc)), "q_xs": _font(int(28 * sc)),
                "small": _font(int(34 * sc)), "tiny": _font(int(28 * sc))}

    def _media_info(e, keys, max_h):
        out = []
        for rel in _e_media(e, keys):
            full = rel if os.path.isabs(rel) else os.path.join(data_dir or ".", rel)
            if not os.path.exists(full):
                continue
            try:
                with Image.open(full) as im:
                    w0, h0 = im.size
                if w0 <= 0 or h0 <= 0:
                    continue
                mw = cw - 24
                sc = min(mw / float(w0), float(max_h) / float(h0))
                out.append((full, int(w0 * sc), int(h0 * sc)))
            except BaseException:
                continue
        return out

    def _block(e, no, fonts, sc):
        """返回 (高度, ops)。ops: t=左对齐文字, tr=右对齐文字, i=图片, l=分隔线"""
        f_no, f_q, f_small, f_tiny = fonts["no"], fonts["q"], fonts["small"], fonts["tiny"]
        lh_q = int(round(56 * sc)); lh_s = int(round(44 * sc)); lh_t = int(round(36 * sc))
        hh = int(round(60 * sc)); gap = int(round(12 * sc))
        ops = []
        y = 0
        ops.append(("t", 0, y, f"{e.get('subject') or ''}-{no:03d}", f_no, (150, 40, 40)))
        meta = " ".join(str(v) for v in [e.get("subject") or "", e.get("status") or ""] if v)
        if meta:
            ops.append(("tr", 0, y + 8, meta, f_tiny, (130, 130, 130)))
        y += hh

        img_q = _media_info(e, ("question_media", "original_media", "question_images",
                                "original_images", "images"), 820)
        img_idea = _media_info(e, ("idea_media",), 560)
        img_ans = _media_info(e, ("answer_media", "solution_media"), 620)

        qtext = _err_title(e)
        if qtext and not qtext.startswith("（未填题干）") and not qtext.startswith("（图片题"):
            for line in _wrap(_md, qtext, f_q, cw - 60, 60):
                ops.append(("t", 0, y, line, f_q, ink_text))
                y += lh_q
            y += gap

        for (path, w, h) in img_q:
            ops.append(("i", 0, y, w, h, path))
            y += h + gap

        if mode == "question":
            if blank:
                box_h = 360
                ops.append(("b", 0, y, cw - 30, box_h))
                y += box_h + gap
            for (path, w, h) in img_ans:
                ops.append(("i", 0, y, w, h, path))
                y += h + gap
        else:
            for label, val, imgs in (("错因", e.get("mistake") or "", []),
                                     ("我的理解", e.get("idea") or "", img_idea),
                                     ("标准答案", e.get("answer") or "", img_ans)):
                has_text = bool(str(val).strip())
                if not has_text and not imgs:
                    continue
                if has_text:
                    ops.append(("t", 0, y, f"【{label}】", f_tiny, (90, 90, 90)))
                    y += lh_t
                    for line in _wrap(_md, val, f_small, cw - 60, 80):
                        ops.append(("t", 10, y, line, f_small, ink_text))
                        y += lh_s
                    y += 6
                for (path, w, h) in imgs:
                    ops.append(("i", 10, y, w, h, path))
                    y += h + gap
        y += 10
        ops.append(("l", 0, y, cw))
        y += 34
        return y, ops

    def _plan(fonts, sc):
        blocks = []
        for i, e in enumerate(items):
            _no = e.get("no")
            no = int(_no) if str(_no or "").isdigit() else (start_no + i)
            h, ops = _block(e, no, fonts, sc)
            blocks.append((e, no, h, ops))
        pages, cur, used = [], [], 0
        for b in blocks:
            if used + b[2] > usable and cur:
                pages.append(cur)
                cur, used = [], 0
            cur.append(b)
            used += b[2]
        if cur:
            pages.append(cur)
        return pages

    fonts = fonts0
    sc = 1.0
    pages = _plan(fonts, sc)
    # auto_fill：只排了 1 页而且太空 → 放大字号/间距填满（不超出一页）
    if auto_fill and len(pages) == 1:
        used = sum(b[2] for b in pages[0])
        if used < usable * 0.62:
            best = None
            for sc2 in (1.12, 1.25, 1.4, 1.55, 1.7, 1.85, 2.0, 2.2, 2.4, 2.6, 2.8, 3.0, 3.2):
                f2 = _fonts_scaled(sc2)
                p2 = _plan(f2, sc2)
                if len(p2) == 1:
                    best = (f2, sc2, p2)
            if best:
                fonts, sc, pages = best

    out = []
    total = len(pages)
    for pi, chunk in enumerate(pages):
        img = Image.new("RGB", (A4_W, A4_H), (255, 255, 255))
        d = ImageDraw.Draw(img)
        first_no = chunk[0][1]
        last_no = chunk[-1][1]
        _page_header(d, left, title, extra, pi, total, first_no, last_no,
                     bind_left_mm, ink_text, ink_line)
        cy = top
        for e, no, h, ops in chunk:
            for op in ops:
                if op[0] == "t":
                    _, dx, dy, text, font, fill = op
                    d.text((left + dx, cy + dy), text, font=font, fill=fill)
                elif op[0] == "tr":
                    _, dx, dy, text, font, fill = op
                    d.text((right, cy + dy), text, font=font, fill=fill, anchor="ra")
                elif op[0] == "l":
                    _, dx, dy, w = op
                    d.line([(left + dx, cy + dy), (left + dx + w, cy + dy)],
                           fill=(225, 225, 225), width=2)
                elif op[0] == "b":
                    _, dx, dy, w, hh2 = op
                    d.rounded_rectangle([left + dx, cy + dy, left + dx + w, cy + dy + hh2],
                                        radius=8, outline=(215, 215, 215), width=2)
                elif op[0] == "i":
                    _, dx, dy, w, h, path = op
                    try:
                        from PIL import Image as _Img
                        _im = _Img.open(path)
                        _im = _im.convert("L").convert("RGB") if ink_saver else _im.convert("RGB")
                        _im = _im.resize((max(1, int(w)), max(1, int(h))), _Img.LANCZOS)
                        img.paste(_im, (int(left + dx), int(cy + dy)))
                    except BaseException:
                        pass
            cy += h
        _page_footer(d, left, pi, total, fonts0["tiny"])
        out.append(img)
    return out


def render_grid_pages(errors, per_page=6, blank=False, mode="question",
                      title="池鱼错题卡", start_no=1, bind_left_mm=0, ink_saver=True,
                      use_images=False, data_dir=None):
    """每页固定 N 题的网格排版（1/2/3/4/6 题），一道题一个卡片。"""
    if mode == "remind":
        return _render_remind_pages(errors, title=title, start_no=start_no,
                                    bind_left_mm=bind_left_mm, ink_saver=ink_saver,
                                    use_images=use_images, data_dir=data_dir)

    try:
        per_page = int(per_page)
    except BaseException:
        per_page = 6
    if per_page not in LAYOUT:
        per_page = 6
    cols, rows = LAYOUT[per_page]
    fonts = _fonts_for()
    left = MARGIN + int(bind_left_mm * MM)
    ink_line = (170, 170, 170) if ink_saver else (150, 150, 150)
    ink_text = (0, 0, 0) if ink_saver else (20, 20, 20)

    items = list(errors) or [{"original": "（还没有错题）"}]
    total_pages = (len(items) + per_page - 1) // per_page
    pages = []
    extra = {"answer": "答案版", "question": "题目版"}.get(mode, "")

    top = 180
    usable_h = A4_H - top - MARGIN - 50
    gap = 30
    cw = (A4_W - left - MARGIN - (cols - 1) * gap) // cols
    chh = (usable_h - (rows - 1) * gap) // rows

    for pi in range(total_pages):
        chunk = items[pi * per_page:(pi + 1) * per_page]
        img = Image.new("RGB", (A4_W, A4_H), (255, 255, 255))
        d = ImageDraw.Draw(img)
        first_no = start_no + pi * per_page
        last_no = first_no + len(chunk) - 1
        _page_header(d, left, title, extra, pi, total_pages, first_no, last_no,
                     bind_left_mm, ink_text, ink_line)
        for i, e in enumerate(chunk):
            r, c = divmod(i, cols)
            x = left + c * (cw + gap)
            y = top + r * (chh + gap)
            _no = e.get("no")
            no = int(_no) if str(_no or "").isdigit() else (first_no + i)
            _draw_card(d, img, e, x, y, cw, chh, mode, no, fonts, ink_text, ink_line,
                       use_images, data_dir)
        _page_footer(d, left, pi, total_pages, fonts["tiny"])
        pages.append(img)
    return pages


def render_custom_pages(items, mode="question", title="池鱼错题卡", start_no=1,
                        bind_left_mm=0, ink_saver=True, use_images=False, data_dir=None):
    """自定义排版：items = [{"err": {...}, "size": "small|mid|big"}, ...]

    全宽卡片，按 小/中/大 决定高度（1/2/3 个行单元），按顺序竖排，
    放不下自动换页。
    """
    fonts = _fonts_for()
    left = MARGIN + int(bind_left_mm * MM)
    ink_line = (170, 170, 170) if ink_saver else (150, 150, 150)
    ink_text = (0, 0, 0) if ink_saver else (20, 20, 20)
    extra = {"answer": "答案版", "question": "题目版"}.get(mode, "")

    top = 180
    usable_h = A4_H - top - MARGIN - 50
    gap = 30
    unit_h = (usable_h - (CUSTOM_ROWS - 1) * gap) / CUSTOM_ROWS
    cw = A4_W - left - MARGIN

    pages = []
    page_items = []       # 当前页的 [(y, h, e)]
    page_ranges = []      # 每页的 (first_no, last_no)
    cur_units = 0
    seq_no = start_no

    def flush(pi, total_pages):
        img = Image.new("RGB", (A4_W, A4_H), (255, 255, 255))
        d = ImageDraw.Draw(img)
        nos = [n for _, _, _, n in page_items]
        first = nos[0] if nos else seq_no
        last = nos[-1] if nos else seq_no
        page_ranges.append((first, last))
        _page_header(d, left, title, extra, pi, total_pages,
                     first, last, bind_left_mm, ink_text, ink_line)
        for y, h, e, no in page_items:
            chh = int(h * unit_h + (h - 1) * gap)
            _draw_card(d, img, e, left, y, cw, chh, mode, no, fonts, ink_text, ink_line,
                       use_images, data_dir)
        _page_footer(d, left, pi, total_pages, fonts["tiny"])
        pages.append(img)

    for item in items:
        e = item.get("err") or {}
        # 支持两种传参：units(1..6) 或 size(小/中/大)
        h = item.get("units")
        if h is None:
            h = SIZE_UNITS.get(item.get("size"), 2)
        h = int(h)
        if h < 1:
            h = 1
        if h > CUSTOM_ROWS:
            h = CUSTOM_ROWS
        if cur_units + h > CUSTOM_ROWS:
            flush(len(pages), 0)
            page_items = []
            cur_units = 0
        y = top + cur_units * (unit_h + gap)
        _no = e.get("no")
        no = int(_no) if str(_no or "").isdigit() else seq_no
        seq_no += 1
        page_items.append((y, h, e, no))
        cur_units += h

    if page_items:
        flush(len(pages), 0)

    # 补上正确的总页数（flush 时还不知道，回填一下页码文字）
    total = len(pages) or 1
    final = []
    for pi, img in enumerate(pages):
        d2 = ImageDraw.Draw(img)
        f_meta = _font(30)
        f_tiny = _font(28)
        # 覆盖右上角页码文字区域
        d2.rectangle([A4_W - MARGIN - 480, 66, A4_W - MARGIN, 120], fill=(255, 255, 255))
        first, last = page_ranges[pi] if pi < len(page_ranges) else (0, 0)
        d2.text((A4_W - MARGIN, 84), f"第 {pi + 1}/{total} 页 · 编号 {first:03d}–{last:03d}",
                font=f_meta, fill=(110, 110, 110), anchor="ra")
        # 覆盖底部页码
        d2.rectangle([A4_W // 2 - 160, A4_H - 66, A4_W // 2 + 160, A4_H - 26], fill=(255, 255, 255))
        d2.text((A4_W // 2, A4_H - 46), f"— {pi + 1} / {total} —",
                font=f_tiny, fill=(120, 120, 120), anchor="mm")
        final.append(img)
    return final


def _render_remind_pages(errors, title="池鱼错题卡", start_no=1, per_page=8,
                         bind_left_mm=0, ink_saver=True, use_images=False, data_dir=None):
    f_title = _font(50, True)
    f_meta = _font(30)
    f_no = _font(34, True)
    f_q = _font(38)
    f_txt = _font(32)
    f_tiny = _font(26)

    left = MARGIN + int(bind_left_mm * MM)
    ink_line = (170, 170, 170)
    ink_text = (0, 0, 0) if ink_saver else (20, 20, 20)

    items = list(errors) or [{"original": "（还没有错题）"}]
    cols, rows = 2, 4
    per_page = cols * rows
    total_pages = (len(items) + per_page - 1) // per_page
    pages = []

    for pi in range(total_pages):
        chunk = items[pi * per_page:(pi + 1) * per_page]
        img = Image.new("RGB", (A4_W, A4_H), (255, 255, 255))
        d = ImageDraw.Draw(img)
        d.text((left, 66), f"{title} · 提醒卡", font=f_title, fill=ink_text)
        first_no = start_no + pi * per_page
        last = first_no + len(chunk) - 1
        d.text((A4_W - MARGIN, 84), f"第 {pi + 1}/{total_pages} 页 · {first_no:03d}–{last:03d}",
               font=f_meta, fill=(110, 110, 110), anchor="ra")
        d.line([(left, 144), (A4_W - MARGIN, 144)], fill=ink_line, width=2)

        if bind_left_mm > 0:
            bx = left - int(6 * MM)
            for yy in range(160, A4_H - 60, 46):
                d.line([(bx, yy), (bx, yy + 18)], fill=(215, 215, 215), width=1)

        top = 176
        gap = 24
        cw = (A4_W - left - MARGIN - gap) // cols
        usable = A4_H - top - MARGIN - 30
        chh = (usable - (rows - 1) * gap) // rows

        for i, e in enumerate(chunk):
            r, c = divmod(i, cols)
            x = left + c * (cw + gap)
            y = top + r * (chh + gap)
            d.rounded_rectangle([x, y, x + cw, y + chh], radius=14, outline=ink_line, width=2)
            ix, iw = x + 20, cw - 40
            cy = y + 16
            _no = e.get("no")
            no = int(_no) if str(_no or "").isdigit() else (first_no + i)
            d.text((ix, cy), f"{no:03d}", font=f_no, fill=(150, 40, 40))
            tag = " ".join(str(v) for v in [e.get("subject") or "",
                                            (e.get("tags") or [""])[0] if e.get("tags") else ""] if v)
            if tag:
                d.text((x + cw - 20, cy + 4), tag, font=f_tiny, fill=(120, 120, 120), anchor="ra")
            cy += 46
            for line in _wrap(d, _err_title(e), f_q, iw, max_lines=2):
                d.text((ix, cy), line, font=f_q, fill=ink_text)
                cy += 44
            cy += 4
            _mis = (e.get("mistake") or "").strip()
            if _mis:
                d.text((ix, cy), "错在：", font=f_tiny, fill=(140, 60, 60))
                lines = _wrap(d, _mis, f_txt, iw - 84, max_lines=2)
                if lines:
                    d.text((ix + 84, cy), lines[0], font=f_txt, fill=(40, 40, 40))
                    cy += 42
                    for ln in lines[1:]:
                        d.text((ix + 84, cy), ln, font=f_txt, fill=(40, 40, 40))
                        cy += 42
            _key = (e.get("answer") or "").strip()
            if _key and cy < y + chh - 20:
                d.text((ix, cy), "关键：", font=f_tiny, fill=(50, 100, 50))
                lines = _wrap(d, _key, f_txt, iw - 84, max_lines=1)
                if lines:
                    d.text((ix + 84, cy), lines[0], font=f_txt, fill=(40, 40, 40))
        d.text((left, A4_H - 62), "提醒卡：只提醒错因与关键一步，不重做；看完打勾即可",
               font=f_tiny, fill=(150, 150, 150))
        pages.append(img)
    return pages


def pages_to_pdf(images, quality=82, progress_cb=None):
    jpegs = []
    _n = len(images)
    for _i, im in enumerate(images):
        buf = io.BytesIO()
        im.convert("RGB").save(buf, format="JPEG", quality=quality)
        jpegs.append(buf.getvalue())
        if progress_cb:
            try:
                progress_cb(_i + 1, _n)
            except BaseException:
                pass

    n = len(jpegs)
    objs = {}
    obj_nums = []
    next_num = 3
    for _ in range(n):
        obj_nums.append((next_num, next_num + 1, next_num + 2))
        next_num += 3

    kids = " ".join(f"{p[0]} 0 R" for p in obj_nums)
    objs[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objs[2] = f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode()

    for idx, jpg in enumerate(jpegs):
        pnum, cnum, inum = obj_nums[idx]
        objs[pnum] = (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                      f"/Resources << /XObject << /Im{idx} {inum} 0 R >> >> "
                      f"/Contents {cnum} 0 R >>").encode()
        content = f"q 595 0 0 842 0 0 cm /Im{idx} Do Q".encode()
        objs[cnum] = b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream"
        objs[inum] = (f"<< /Type /XObject /Subtype /Image /Width {A4_W} /Height {A4_H} "
                      f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
                      f"/Length {len(jpg)} >>\nstream\n").encode() + jpg + b"\nendstream"

    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for num in sorted(objs):
        offsets[num] = len(out)
        out += f"{num} 0 obj\n".encode() + objs[num] + b"\nendobj\n"
    xref_pos = len(out)
    max_num = max(objs) + 1
    out += f"xref\n0 {max_num}\n".encode()
    out += b"0000000000 65535 f \n"
    for num in range(1, max_num):
        if num in offsets:
            out += f"{offsets[num]:010d} 00000 n \n".encode()
        else:
            out += b"0000000000 65535 f \n"
    out += (f"trailer\n<< /Size {max_num} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n").encode()
    return bytes(out)
