# -*- coding: utf-8 -*-
"""导出 Word 可直接打开的 RTF：干净、带页码、按版本输出。

- 提醒卡（remind）：编号 + 题干 + 错因 + 我的理解（不重做，不留白）
- 题目版（question）：编号 + 题干 + 留白（重做用）
- 答案版（answer）：编号 + 题干 + 错因 + 我的理解 + 答案

纯 Python、零依赖，WPS / Word 都能直接打开打印。
"""
import io


def _esc(s):
    out = []
    for ch in str(s):
        o = ord(ch)
        if ch in "\\{}":
            out.append("\\" + ch)
        elif o == "\n":
            out.append("\\line ")
        elif o < 128:
            out.append(ch)
        else:
            if o > 32767:
                o -= 65536
            out.append("\\u%d?" % o)
    return "".join(out)


def _esc_multi(s):
    """多行文本：保留行首缩进与换行。"""
    out = []
    for line in str(s).split("\n"):
        stripped = line.lstrip(" ")
        lead = len(line) - len(stripped)
        out.append("\\u160?" * lead + _esc(stripped))
    return "\\line ".join(out)


def _label(text):
    """灰色小标签"""
    return r"\cf1\fs18 %s\cf0\fs22 " % _esc(text)


def errors_to_rtf(items, title="池鱼错题卡", with_answer=False, bind_left_mm=0,
                  mode=None, blank_lines=0, subtitle=""):
    """生成 RTF bytes。

    mode: None 时按 with_answer 推断（True→answer，False→remind）
    blank_lines: 题目版每题留白空行数
    """
    if mode is None:
        mode = "answer" if with_answer else "remind"
    left = int(1440 * (25 + bind_left_mm) / 25.4)  # twips：左边距 + 装订边

    parts = [
        r"{\rtf1\ansi\ansicpg936\deff0",
        r"{\fonttbl{\f0\fnil\fcharset134 Microsoft YaHei;}}",
        r"{\colortbl;\red0\green0\blue0;\red120\green120\blue120;}",
        r"\paperw11906\paperh16838",
        r"\margl%d\margr1134\margt1134\margb1134" % left,
        r"\f0\fs22",
        # 页眉：右上角标题
        r"{\header\pard\qr\cf1\fs18 %s\par}" % _esc(title),
        # 页脚：居中最底部页码
        r"{\footer\pard\qc\cf1\fs18 第 {\field{\*\fldinst PAGE}{\fldrslt 1}} 页\par}",
    ]

    # 文档标题
    parts.append(r"\pard\qc\b\fs40 %s\b0\fs22\par" % _esc(title))
    if subtitle:
        parts.append(r"\pard\qc\cf1\fs18 %s\cf0\par" % _esc(subtitle))
    parts.append(r"\pard\par")

    for i, e in enumerate(items, 1):
        raw_no = e.get("no")
        no = int(raw_no) if str(raw_no or "").isdigit() else i
        q = (e.get("original") or e.get("question") or "（未填题干）")
        q = str(q)[:600]

        # 编号 + 题干
        parts.append(r"\pard\sb260\b\fs30 %03d\b0\fs24\par" % no)
        parts.append(r"\pard\li120\fs24 %s\par" % _esc_multi(q))

        if mode in ("remind", "answer"):
            mis = (e.get("mistake") or "").strip()
            if mis:
                parts.append(r"\pard\li120\sb50 %s%s\par" % (_label("【错因】"), _esc_multi(mis[:400])))
            idea = (e.get("idea") or "").strip()
            if idea:
                parts.append(r"\pard\li120\sb40 %s%s\par" % (_label("【我的理解】"), _esc_multi(idea[:400])))
            if mode == "answer":
                ans = (e.get("answer") or "").strip()
                if ans:
                    parts.append(r"\pard\li120\sb40 %s%s\par" % (_label("【答案】"), _esc_multi(ans[:800])))

        if mode == "question" and blank_lines > 0:
            for _ in range(blank_lines):
                parts.append(r"\pard\li120\sb160\par")

        # 分隔线
        parts.append(r"\pard\brdrb\brdrs\brdrw8\brsp40\par")

    parts.append("}")
    return "".join(parts).encode("ascii", "ignore")
