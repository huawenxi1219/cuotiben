# -*- coding: utf-8 -*-
"""排版引擎逻辑单测：不重叠、不超页、块数守恒、每页题数、宽度合法。"""
import io
import os
import sys

sys.path.insert(0, r"C:\myapp\_pcwork")
import workbench as wb  # noqa: E402

PASS, FAIL = [], []


def check(name, fn):
    try:
        fn()
        PASS.append(name)
    except Exception as ex:
        FAIL.append((name, "%s: %s" % (type(ex).__name__, ex)))


def mk(n, subject="数学", wide=None, cols=None, hide=None, h=None):
    rows = []
    for i in range(1, n + 1):
        e = {
            "no": i,
            "code": "%s-%03d" % (subject, i),
            "subject": subject,
            "original": "第%d题：已知函数 f(x)=x²-4x+%d，求最值。" % (i, i),
            "mistake": "错因 %d：漏了端点" % i,
            "idea": "理解 %d：先看对称轴" % i,
            "answer": "答案 %d" % i,
            "timestamp": i,
        }
        if wide:
            e["wide"] = wide
        if cols:
            e["cols"] = cols
        if hide:
            e["hide"] = hide
        if h:
            e["block_h"] = h
        rows.append(e)
    return rows


def lay(mode="remind", per=0, bind=20):
    return wb.Layout(bind_mm=bind, mode=mode, per_page=per)


def t_basic():
    L = lay()
    rows = mk(10)
    pages = L.pack(rows)
    cnt = sum(len(p) for p in pages)
    assert cnt == 10, "块数不守恒 %d" % cnt
    for p in pages:
        for b in p:
            assert b["w"] <= L.content_w + 0.01, "块超宽 %.1f" % b["w"]
            assert b["x"] + b["w"] <= L.content_w + 0.05, "块越右边界"
            assert b["y"] + b["h"] <= L.avail_h + 0.05, "块越下边界 (%.1f+%.1f>%.1f)" % (b["y"], b["h"], L.avail_h)


def t_no_overlap():
    L = lay()
    for per in (0, 2, 3, 5):
        L2 = lay(per=per)
        pages = L2.pack(mk(12))
        for p in pages:
            for i in range(len(p)):
                for j in range(i + 1, len(p)):
                    a, b = p[i], p[j]
                    ox = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
                    oy = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
                    assert not (ox > 0.2 and oy > 0.2), "块重叠 per=%d" % per


def t_per_page():
    for per in (1, 2, 3, 4, 6):
        L = lay(per=per)
        pages = L.pack(mk(13))
        for i, p in enumerate(pages[:-1]):
            assert len(p) <= per, "per=%d 时第 %d 页有 %d 块" % (per, i + 1, len(p))


def t_half_pair():
    L = lay()
    rows = mk(5)
    rows[0]["wide"] = "half"
    rows[1]["wide"] = "half"
    p = L.pack(rows)[0]
    a, b = p[0], p[1]
    assert abs(a["w"] - b["w"]) < 0.2, "两块宽度不一致"
    assert abs(a["y"] - b["y"]) < 0.2, "半宽两块不在同一行"
    assert b["x"] >= a["x"] + a["w"] - 0.2, "半宽两块位置不对"


def t_third():
    L = lay()
    rows = mk(4)
    for r in rows[:3]:
        r["block_w"] = (L.content_w - 2 * L.card_gap) / 3.0
    p = L.pack(rows)[0]
    ys = [round(b["y"], 1) for b in p[:3]]
    assert len(set(ys)) == 1, "三块三分宽不在同一行 %s" % ys


def t_empty():
    L = lay()
    assert L.pack([]) == [[]], "空列表应返回一页空"


def t_long_text():
    """超长题干不能超出页面高度（会换页）。"""
    L = lay()
    rows = mk(3)
    rows[0]["original"] = "很长的题目：" + ("测试内容" * 400)
    pages = L.pack(rows)
    for p in pages:
        for b in p:
            assert b["h"] <= L.avail_h + 0.05, "超长块高度 %.1f 超过页高" % b["h"]


def t_question_mode():
    L = lay(mode="question")
    pages = L.pack(mk(6))
    assert sum(len(p) for p in pages) == 6


def t_hide_fields():
    L = lay()
    a = mk(1)[0]
    h1 = L.content_h(dict(a), L.content_w)
    b = dict(a)
    b["hide"] = ["mistake", "idea"]
    h2 = L.content_h(b, L.content_w)
    assert h2 < h1, "隐藏字段后高度没变小 (%.1f vs %.1f)" % (h2, h1)


def t_cols2():
    L = lay()
    a = mk(1)[0]
    a["cols"] = 2
    pages = L.pack([a])
    assert sum(len(p) for p in pages) == 1


def t_bind_margin():
    for bind in (0, 20, 25, 30):
        L = lay(bind=bind)
        assert abs(L.content_w - (210 - bind - L.mr)) < 0.01, "装订边 %s 时内容宽度错" % bind
        pages = L.pack(mk(4))
        for p in pages:
            for b in p:
                assert b["x"] + b["w"] <= L.content_w + 0.05


def t_multi_subject_html():
    rows = mk(3, "数学") + mk(2, "物理")
    L = lay()
    html = wb.build_html(rows, "错题卡", "remind", 0, L, "全部 · 提醒卡", False)
    assert "数学-001" in html and "物理-001" in html, "缺题号"
    # 页码按学科独立
    import re
    heads = re.findall(r"<b>([^<]+)</b><span>第 (\d+) / (\d+) 页</span>", html)
    subs = {}
    for name, pi, tot in heads:
        subs.setdefault(name, []).append((int(pi), int(tot)))
    for name, lst in subs.items():
        assert lst[0][0] == 1, "%s 没从第 1 页开始" % name
        assert all(t == lst[0][1] for _, t in lst), "%s 总页数不一致" % name


def t_html_no_placeholder():
    L = lay()
    html = wb.build_html(mk(2), "错题卡", "remind", 0, L, "x", False)
    assert "%(" not in html, "CSS 占位符残留"
    assert "@page" in html and "297mm" in html, "A4 尺寸缺失"


tests = [
    ("基础不越界", t_basic), ("不重叠", t_no_overlap), ("每页题数", t_per_page),
    ("半宽并排", t_half_pair), ("三分宽", t_third), ("空列表", t_empty),
    ("超长题干", t_long_text), ("题目版", t_question_mode), ("隐藏字段", t_hide_fields),
    ("双栏", t_cols2), ("装订边", t_bind_margin), ("多学科页码", t_multi_subject_html),
    ("HTML 无占位符", t_html_no_placeholder),
]
for n, f in tests:
    check(n, f)

print("=" * 50)
print("通过 %d / %d" % (len(PASS), len(tests)))
for n, m in FAIL:
    print("  ✗", n, "->", m)
if not FAIL:
    print("全部通过 ✅")
