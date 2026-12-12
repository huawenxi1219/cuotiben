# -*- coding: utf-8 -*-
"""第二轮自检：并发写入、脏数据容错、带图 PDF、性能。"""
import io
import json
import threading
import time
import urllib.request

BASE = "http://127.0.0.1:8766"
PASS, FAIL = [], []


def check(name, fn):
    try:
        fn()
        PASS.append(name)
    except Exception as ex:
        FAIL.append((name, "%s: %s" % (type(ex).__name__, str(ex)[:160])))


def post(path, obj):
    req = urllib.request.Request(BASE + path, data=json.dumps(obj).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    return urllib.request.urlopen(req, timeout=30).read()


def state():
    return json.loads(urllib.request.urlopen(BASE + "/api/state", timeout=20).read().decode())


def t_concurrent():
    """10 个并发新建，一条都不能丢。"""
    before = state()["total"]
    errs = []

    def make(i):
        try:
            post("/api/create", {"subject": "并发", "original": "并发题 %d" % i})
        except Exception as e:
            errs.append(str(e))

    ths = [threading.Thread(target=make, args=(i,)) for i in range(10)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    after = state()
    got = [e for e in after["errors"] if e["subject"] == "并发"]
    # 清理
    for e in got:
        post("/api/delete", {"id": e["id"]})
    if errs:
        raise AssertionError("并发请求出错: %s" % errs[:2])
    if len(got) < 10:
        raise AssertionError("并发丢数据：期望 10 条，实际 %d 条（之前 %d）" % (len(got), before))


def t_dirty_jsonl():
    """往 errors.jsonl 里塞坏行，接口不能崩。"""
    p = r"C:\myapp\data\errors.jsonl"
    orig = io.open(p, "rb").read()
    try:
        with io.open(p, "ab") as f:
            f.write(b"\xef\xbb\xbf\n")          # 只有 BOM + 空行
            f.write(b"{broken json\n")          # 坏行
            f.write(json.dumps({"type":"error","subject":"脏数据","original":"ok","no":999}, ensure_ascii=False).encode("utf-8") + b"\n")
        st = state()
        assert "total" in st, "脏数据后接口异常"
        assert any(e["subject"] == "脏数据" for e in st["errors"]), "好行没读出来"
        # 清理
        for e in st["errors"]:
            if e["subject"] == "脏数据":
                post("/api/delete", {"id": e["id"]})
    finally:
        io.open(p, "wb").write(orig)


def t_pdf_with_image():
    from PIL import Image
    buf = io.BytesIO()
    im = Image.new("RGB", (900, 600), (250, 250, 245))
    im.save(buf, "JPEG")
    req = urllib.request.Request(BASE + "/api/upload?name=pic.jpg", data=buf.getvalue(), method="POST")
    up = json.loads(urllib.request.urlopen(req, timeout=20).read().decode())
    post("/api/create", {"subject": "带图", "original": "带图题目", "images": [up["file"]]})
    try:
        r = urllib.request.urlopen(BASE + "/export/pdf?mode=question&mark_printed=0", timeout=120)
        d = r.read()
        assert d[:4] == b"%PDF", "不是 PDF"
        assert len(d) > 60000, "带图 PDF 太小 %d" % len(d)
        # 预览里应该有 data:image
        h = urllib.request.urlopen(BASE + "/preview?mode=question", timeout=30).read().decode()
        assert "data:image/jpeg;base64" in h, "预览里没有内嵌图片"
    finally:
        for e in state()["errors"]:
            if e["subject"] == "带图":
                post("/api/delete", {"id": e["id"]})


def t_perf_render():
    """200 道题生成预览要够快。"""
    ids = []
    for i in range(200):
        post("/api/create", {"subject": "性能", "original": "性能题 %d：求最值并说明理由。" % i,
                             "mistake": "错因 %d" % i, "idea": "理解 %d" % i})
    try:
        t0 = time.time()
        h = urllib.request.urlopen(BASE + "/preview?mode=remind&per_page=0", timeout=120).read().decode()
        dt = time.time() - t0
        assert "class='page'" in h, "预览空"
        assert dt < 25, "200 题渲染太慢：%.1fs" % dt
        print("    200 题渲染 %.2fs，%d 页" % (dt, h.count("class='page'")))
    finally:
        for e in state()["errors"]:
            if e["subject"] == "性能":
                post("/api/delete", {"id": e["id"]})


def t_ai_config_roundtrip():
    j = json.loads(urllib.request.urlopen(BASE + "/api/ai/config", timeout=10).read().decode())
    assert "model" in j and "base_url" in j, "配置结构异常"
    assert j.get("api_key", "").endswith("…") or not j.get("api_key"), "key 没脱敏"


def t_archive_after_clean():
    r = urllib.request.urlopen(BASE + "/api/export/archive", timeout=20)
    b = r.read().decode("utf-8")
    assert "错题本档案" in b


def t_notes_roundtrip():
    post("/api/notes/add", {"subject": "自检2", "content": "第二轮笔记"})
    j = json.loads(urllib.request.urlopen(BASE + "/api/notes", timeout=10).read().decode())
    hit = [n for n in j["notes"] if n["content"] == "第二轮笔记"]
    assert hit, "笔记没存上"
    post("/api/notes/delete", {"id": hit[0]["id"]})
    j2 = json.loads(urllib.request.urlopen(BASE + "/api/notes", timeout=10).read().decode())
    assert not [n for n in j2["notes"] if n["content"] == "第二轮笔记"], "笔记没删掉"


tests = [
    ("并发写入", t_concurrent), ("脏数据容错", t_dirty_jsonl), ("带图 PDF", t_pdf_with_image),
    ("200题性能", t_perf_render), ("AI配置", t_ai_config_roundtrip),
    ("档案", t_archive_after_clean), ("笔记往返", t_notes_roundtrip),
]
for n, f in tests:
    check(n, f)

print("=" * 50)
print("通过 %d / %d" % (len(PASS), len(tests)))
for n, m in FAIL:
    print("  ✗", n, "->", m)
if not FAIL:
    print("全部通过 ✅")
