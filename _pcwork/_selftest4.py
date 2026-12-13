# -*- coding: utf-8 -*-
"""第四轮：导入页流程(auto=0)、空数据、超长文本、并发 AI。"""
import io
import json
import time
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8766"
PASS, FAIL = [], []




def _cleanup_orphan_images():
    import glob, os
    BASE = 'http://127.0.0.1:8766'
    try:
        st = json.loads(urllib.request.urlopen(BASE + '/api/state', timeout=15).read().decode())
    except BaseException:
        return
    used = set()
    for e in st['errors']:
        for im in (e.get('images') or []):
            used.add(im)
        for arr in (e.get('field_images') or {}).values():
            for im in (arr or []):
                used.add(im)
    for f in glob.glob(r'C:\myapp\data\images\*'):
        b = os.path.basename(f)
        if b in used:
            continue
        try:
            post('/api/image/delete', {'file': b})
        except BaseException:
            pass

def check(name, fn):
    try:
        fn()
        PASS.append(name)
    except Exception as ex:
        FAIL.append((name, "%s: %s" % (type(ex).__name__, str(ex)[:180])))


def state():
    return json.loads(urllib.request.urlopen(BASE + "/api/state", timeout=20).read().decode())


def post(path, obj):
    req = urllib.request.Request(BASE + path, data=json.dumps(obj).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    return urllib.request.urlopen(req, timeout=30).read()


def photo(w=600, h=400, txt="题目：求 f(x)=x² 的最小值。"):
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new("RGB", (w, h), (250, 249, 245))
    d = ImageDraw.Draw(im)
    try:
        f = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 26)
    except Exception:
        f = ImageFont.load_default()
    d.text((30, 30), txt, font=f, fill=(20, 20, 20))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=86)
    return buf.getvalue()


def t_import_flow():
    """PC 导入页：上传(auto=0) → 待处理 → 建错题 → 不再待处理。"""
    req = urllib.request.Request(BASE + "/api/upload?name=imp.jpg", data=photo(), method="POST")
    up = json.loads(urllib.request.urlopen(req, timeout=30).read().decode())
    assert up.get("ok"), "上传失败"
    pend = json.loads(urllib.request.urlopen(BASE + "/api/pending", timeout=10).read().decode())
    assert any(f["file"] == up["file"] for f in pend["files"]), "没进待处理"
    post("/api/create", {"subject": "导入测试", "original": "导入页建题", "images": [up["file"]]})
    st = state()
    hit = [e for e in st["errors"] if e["subject"] == "导入测试"]
    assert hit, "没建成错题"
    pend2 = json.loads(urllib.request.urlopen(BASE + "/api/pending", timeout=10).read().decode())
    assert not any(f["file"] == up["file"] for f in pend2["files"]), "建完还在待处理"
    post("/api/delete", {"id": hit[0]["id"]})


def t_empty_preview():
    """把题全删了，预览/PDF 不能崩。"""
    st = state()
    backup = [e["id"] for e in st["errors"]]
    # 不真删数据，改用不存在的学科筛选
    h = urllib.request.urlopen(BASE + "/preview?mode=remind&subject=" + urllib.parse.quote("不存在的学科"), timeout=20).read().decode()
    assert "没有符合条件的错题" in h or h.count("class='page'") >= 1, "空学科预览异常"
    d = urllib.request.urlopen(BASE + "/export/pdf?mode=remind&subject=" + urllib.parse.quote("不存在的学科") + "&mark_printed=0", timeout=90).read()
    assert d[:4] == b"%PDF", "空数据 PDF 异常"


def t_long_text():
    post("/api/create", {"subject": "长文", "original": "超长题目：" + ("这是很长的一段题干内容。" * 120),
                         "mistake": "错因：" + ("很长的错因。" * 80)})
    try:
        h = urllib.request.urlopen(BASE + "/preview?mode=remind&per_page=0", timeout=60).read().decode()
        assert "class='page'" in h, "长文预览空"
        d = urllib.request.urlopen(BASE + "/export/pdf?mode=remind&per_page=0&mark_printed=0", timeout=120).read()
        assert d[:4] == b"%PDF" and len(d) > 10000, "长文 PDF 异常"
    finally:
        for e in state()["errors"]:
            if e["subject"] == "长文":
                post("/api/delete", {"id": e["id"]})


def t_parallel_ai():
    """两张图同时上传，都要建出题并识别。"""
    import urllib.parse
    codes = []
    for i in range(2):
        req = urllib.request.Request(
            BASE + "/api/upload?name=p%d.jpg&auto=1&subject=" % i + urllib.parse.quote("数学"),
            data=photo(txt="并行测试第%d题：求 x²-2x+1 的最小值。" % i), method="POST")
        codes.append(json.loads(urllib.request.urlopen(req, timeout=30).read().decode()).get("code"))
    time.sleep(45)
    st = state()
    found = [e for e in st["errors"] if "并行测试" in (e.get("title") or "")]
    try:
        assert len(found) == 2, "并行识别只成功 %d/2" % len(found)
        print("    并行识别:", [(e["code"], e["title"][:20]) for e in found])
    finally:
        for e in found:
            post("/api/delete", {"id": e["id"]})


def t_bind_zero():
    h = urllib.request.urlopen(BASE + "/preview?mode=remind&bind=0", timeout=20).read().decode()
    assert "class='page'" in h, "装订边 0 时预览异常"


def t_mode_all():
    for mode in ("remind", "answer", "question"):
        d = urllib.request.urlopen(BASE + "/export/pdf?mode=%s&mark_printed=0" % mode, timeout=90).read()
        assert d[:4] == b"%PDF", "%s 导出失败" % mode


tests = [
    ("导入页流程", t_import_flow), ("空数据预览", t_empty_preview),
    ("超长文本", t_long_text), ("并行AI识别", t_parallel_ai),
    ("装订边0", t_bind_zero), ("三种版本导出", t_mode_all),
]
for n, f in tests:
    check(n, f)

_cleanup_orphan_images()
print("=" * 50)
print("通过 %d / %d" % (len(PASS), len(tests)))
for n, m in FAIL:
    print("  ✗", n, "->", m)
if not FAIL:
    print("全部通过 ✅")
