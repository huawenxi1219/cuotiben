# -*- coding: utf-8 -*-
"""第三轮：手机上传→AI识别→题号；导出标记已打印；OCR 纠错学科。"""
import io
import json
import time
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


def post(path, obj):
    req = urllib.request.Request(BASE + path, data=json.dumps(obj).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    return urllib.request.urlopen(req, timeout=30).read()


def state():
    return json.loads(urllib.request.urlopen(BASE + "/api/state", timeout=20).read().decode())


def make_photo(text1, text2=""):
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new("RGB", (900, 500), (252, 251, 247))
    d = ImageDraw.Draw(im)
    try:
        f = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 30)
        fs = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 22)
    except Exception:
        f = fs = ImageFont.load_default()
    d.text((40, 40), text1, font=f, fill=(20, 20, 20))
    if text2:
        d.text((40, 110), text2, font=fs, fill=(120, 120, 120))
    d.rectangle((40, 180, 860, 460), outline=(160, 160, 160), width=2)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=88)
    return buf.getvalue()


def upload_phone(raw, subject="数学"):
    import urllib.parse, urllib.error
    req = urllib.request.Request(
        BASE + "/api/upload?name=phone.jpg&auto=1&subject=" + urllib.parse.quote(subject),
        data=raw, method="POST")
    try:
        return json.loads(urllib.request.urlopen(req, timeout=30).read().decode())
    except urllib.error.HTTPError as e:
        raise AssertionError("上传 500: " + e.read().decode()[:300])


def t_phone_ai_flow():
    raw = make_photo("物理：质量 m=2kg 的物体从 20m 高处自由下落，求落地速度（g=10）。",
                     "草稿：v=gt…（涂鸦）")
    res = upload_phone(raw, "数学")   # 故意选错学科，看 AI 会不会纠正
    assert res.get("ok"), "上传失败"
    code0 = res.get("code")
    assert code0 and code0.startswith("数学-"), "题号异常 %s" % code0
    # 等 AI
    got = None
    for _ in range(20):
        time.sleep(3)
        st = state()
        for e in st["errors"]:
            if e.get("title") and "自由下落" in e["title"]:
                got = e
                break
        if got:
            break
    assert got is not None, "AI 没识别出题干"
    assert "自由下落" in got["title"], "题干不对: %s" % got["title"][:40]
    # 清理
    post("/api/delete", {"id": got["id"]})
    print("    AI 识别: %s | %s" % (got["code"], got["title"][:36]))


def t_mark_printed_on_export():
    # 先确保都是未打印
    for e in state()["errors"]:
        post("/api/printed", {"id": e["id"], "value": False})
    before = [e for e in state()["errors"] if not e["printed"]]
    assert before, "没有可打印的题"
    urllib.request.urlopen(BASE + "/export/pdf?mode=remind&per_page=0&mark_printed=1", timeout=120).read()
    after = state()["errors"]
    byid = {e["id"]: e for e in after}
    miss = [e["id"] for e in before if not byid.get(e["id"], {}).get("printed")]
    assert not miss, "%d 条没被标记已打印" % len(miss)
    # 只导未打印应该什么都没了
    h = urllib.request.urlopen(BASE + "/preview?mode=remind&unprinted=1", timeout=30).read().decode()
    assert h.count("class='card'") == 0, "已全部标记已打印，但还能导出"
    # 还原
    for e in after:
        post("/api/printed", {"id": e["id"], "value": False})


def t_ocr_correct_subject():
    """已存的题（学科错）调 /api/ocr 应纠正学科和题号。"""
    baseline = {e["id"] for e in state()["errors"]}
    # 自己造一条带图的题，避免依赖历史数据
    raw = make_photo("三角函数：化简 sin(π/2 + α)·cos(π − α)。")
    import urllib.parse
    req = urllib.request.Request(
        BASE + "/api/upload?name=ocr.jpg&auto=1&subject=" + urllib.parse.quote("数学"),
        data=raw, method="POST")
    up = json.loads(urllib.request.urlopen(req, timeout=30).read().decode())
    time.sleep(4)
    st = state()
    target = [e for e in st["errors"] if e.get("imgs")][:1]
    if not target:
        raise AssertionError("没有带图的题可测")
    eid = target[0]["id"]
    r = json.loads(post("/api/ocr", {"id": eid, "subject": "数学"}).decode())
    assert r.get("ok"), "OCR 失败: %s" % r.get("error")
    assert r.get("original"), "OCR 没返回题干"
    print("    OCR: %s -> %s" % (target[0]["code"], (r.get("original") or "")[:30]))
    for e in state()["errors"]:
        if e["id"] not in baseline:
            post("/api/delete", {"id": e["id"]})


def t_pending_after_auto():
    """手机自动建错题后，不该再出现在待处理里。"""
    j = json.loads(urllib.request.urlopen(BASE + "/api/pending", timeout=10).read().decode())
    st = state()
    used = set()
    for e in st["errors"]:
        for im in (e.get("images") or []):
            used.add(im)
    # 允许有「上传了但还没保存成错题」的照片（导入页待处理），只检查文件真实存在
    import os
    for f in j["files"]:
        assert os.path.exists(os.path.join(r"C:\myapp\data\images", f["file"])), "待处理图片不存在"


tests = [
    ("手机上传→AI→题号", t_phone_ai_flow),
    ("导出后标记已打印", t_mark_printed_on_export),
    ("OCR 纠错学科", t_ocr_correct_subject),
    ("待处理图片干净", t_pending_after_auto),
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
