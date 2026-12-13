# -*- coding: utf-8 -*-
"""第六轮：字段挂图 / 预设 / 手机查看页 / 边界情况。"""
import io
import json
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8766"
PASS, FAIL = [], []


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


def mk_photo():
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (640, 420), (250, 250, 245))
    ImageDraw.Draw(im).text((30, 30), "field photo test", fill=(20, 20, 20))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=86)
    return b.getvalue()


UPLOADED = []


def _clean_imgs():
    for fn in UPLOADED:
        try:
            post("/api/image/delete", {"file": fn})
        except BaseException:
            pass


def upload(name="fx.jpg"):
    import urllib.parse
    req = urllib.request.Request(BASE + "/api/upload?name=" + urllib.parse.quote(name),
                                 data=mk_photo(), method="POST")
    j = json.loads(urllib.request.urlopen(req, timeout=30).read().decode())
    UPLOADED.append(j.get("file"))
    return j


def t_attach_flow():
    st = state()
    eid = st["errors"][0]["id"]
    up = upload()
    fn = up["file"]
    post("/api/attach", {"id": eid, "field": "mistake", "file": fn})
    e = [x for x in state()["errors"] if x["id"] == eid][0]
    assert fn in e["field_images"].get("mistake", []), "错因图没挂上"
    # 重复挂同一张不能重复
    post("/api/attach", {"id": eid, "field": "mistake", "file": fn})
    e = [x for x in state()["errors"] if x["id"] == eid][0]
    assert e["field_images"]["mistake"].count(fn) == 1, "重复挂图没去重"
    # 预览带图
    h = urllib.request.urlopen(BASE + "/preview?mode=remind", timeout=30).read().decode()
    assert "data:image/jpeg" in h, "预览里没有字段图"
    # 卸下
    post("/api/detach", {"id": eid, "field": "mistake", "file": fn})
    e = [x for x in state()["errors"] if x["id"] == eid][0]
    assert fn not in e["field_images"].get("mistake", []), "卸图失败"


def t_attach_bad():
    post("/api/attach", {"id": "不存在", "field": "mistake", "file": "x.jpg"})
    post("/api/attach", {"id": state()["errors"][0]["id"], "field": "乱写", "file": ""})
    post("/api/detach", {"id": "不存在", "field": "mistake", "file": "x"})
    assert "total" in state(), "异常 attach 后服务异常"


def t_preset_edge():
    st = state()
    for p in ("auto", "full", "half", "third", "clear", "乱写"):
        r = json.loads(post("/api/layout/preset", {"preset": p, "bind": 20}).decode())
        assert r.get("ok"), "预设 %s 失败" % p
    post("/api/layout/preset", {"preset": "auto", "bind": "abc"})
    assert "total" in state(), "预设异常参数后服务异常"


def t_mobile_view():
    h = urllib.request.urlopen(BASE + "/m", timeout=20).read().decode()
    assert "池鱼错题" in h and "/api/state" in h, "手机页内容异常"
    assert "viewport" in h, "缺 viewport"
    assert len(h) > 2000, "手机页太小"


def t_field_imgs_in_state():
    e = state()["errors"][0]
    assert "field_images" in e and "field_imgs" in e, "state 缺字段图"


def t_print_modes_with_field_imgs():
    st = state()
    eid = st["errors"][0]["id"]
    up = upload("fm.jpg")
    post("/api/attach", {"id": eid, "field": "answer", "file": up["file"]})
    try:
        for mode in ("remind", "answer", "question"):
            d = urllib.request.urlopen(BASE + "/export/pdf?mode=%s&mark_printed=0" % mode, timeout=120).read()
            assert d[:4] == b"%PDF", "%s 导出失败" % mode
    finally:
        post("/api/detach", {"id": eid, "field": "answer", "file": up["file"]})


def t_no_orphan_after():
    """挂图后图片不该出现在待处理里。"""
    st = state()
    eid = st["errors"][0]["id"]
    up = upload("fo.jpg")
    post("/api/attach", {"id": eid, "field": "idea", "file": up["file"]})
    try:
        pend = json.loads(urllib.request.urlopen(BASE + "/api/pending", timeout=15).read().decode())
        assert not any(f["file"] == up["file"] for f in pend["files"]), "挂上的图还在待处理区"
    finally:
        post("/api/detach", {"id": eid, "field": "idea", "file": up["file"]})


tests = [
    ("字段挂图", t_attach_flow), ("挂图异常", t_attach_bad), ("预设边界", t_preset_edge),
    ("手机查看页", t_mobile_view), ("state字段图", t_field_imgs_in_state),
    ("带字段图导出", t_print_modes_with_field_imgs), ("挂图后不残留", t_no_orphan_after),
]
for n, f in tests:
    check(n, f)
_clean_imgs()

print("=" * 50)
print("通过 %d / %d" % (len(PASS), len(tests)))
for n, m in FAIL:
    print("  ✗", n, "->", m)
if not FAIL:
    print("全部通过 ✅")
