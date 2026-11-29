# -*- coding: utf-8 -*-
"""把拍照题目处理成「打印友好」的黑白图（重写版，逻辑更稳）。

步骤：
1. 灰度 + 轻微锐化
2. 用相对亮度定位“深色笔画”，裁掉桌面背景
3. 用相对阈值二值化（比 Otsu 更抗灰底）
4. 保证白底黑字；黑太多就反相
"""
import os

from PIL import Image, ImageOps, ImageFilter


def _bbox_of_dark(g):
    """用深色像素找到内容区域"""
    probe = g.point(lambda p: 255 if p < 150 else 0, mode="L")
    bb = probe.getbbox()
    return bb


def clean_for_print(src_path, dest_dir):
    try:
        os.makedirs(dest_dir, exist_ok=True)
        im = Image.open(src_path).convert("RGB")
        if im.width > 1400:
            im = im.resize((1400, int(im.height * 1400 / im.width)), Image.LANCZOS)

        g = ImageOps.grayscale(im)
        g = g.filter(ImageFilter.SHARPEN)

        # 定位并裁剪
        bb = _bbox_of_dark(g)
        if bb:
            pad = 30
            l, t, r, b = bb
            W, H = g.size
            area = (r - l) * (b - t)
            if 0.01 < area / (W * H) < 0.97:
                g = g.crop((max(0, l - pad), max(0, t - pad),
                            min(W, r + pad), min(H, b + pad)))

        # 相对阈值：均值 × 0.78（灰底也能压成白）
        hist = g.histogram()
        total = sum(hist) or 1
        mean = sum(i * hist[i] for i in range(256)) / total
        thr = max(70, min(200, int(mean * 0.78)))
        bw = g.point(lambda p: 0 if p < thr else 255, mode="L")

        # 极端情况兜底
        px = list(bw.getdata())
        black = sum(1 for v in px if v < 128) / max(1, len(px))
        if black < 0.002:          # 几乎全白：阈值抬高再试
            bw = g.point(lambda p: 0 if p < min(230, thr + 45) else 255, mode="L")
        elif black > 0.6:          # 几乎全黑：反相
            bw = ImageOps.invert(bw)

        # 加粗笔画：要用 MinFilter（白底黑字时把黑扩开），MaxFilter 会吃掉细线
        bw = bw.filter(ImageFilter.MinFilter(3))

        out = os.path.join(dest_dir, "p_" + os.path.basename(src_path).rsplit(".", 1)[0] + ".png")
        bw.save(out, optimize=True)
        return out
    except BaseException:
        return None
