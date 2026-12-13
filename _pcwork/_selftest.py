# -*- coding: utf-8 -*-
"""电脑工作台自检：所有 API 端点 + 异常输入 + 排版引擎逻辑。"""
import io
import json
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8766"
PASS = []
FAIL = []


_UPLOADED = []


def _cleanup_upload():
    for fn in _UPLOADED:
        try:
            post("/api/image/delete", {"file": fn})
        except BaseException:
            pass


def check(name, fn):
    try:
        fn()
        PASS.append(name)
    except Exception as ex:
        FAIL.append((name, str(ex)[:160]))


def get(path, timeout=20):
    return urllib.request.urlopen(BASE + path, timeout=timeout)


def post(path, obj=None, raw=None, timeout=30):
    data = raw if raw is not None else json.dumps(obj or {}).encode()
    req = urllib.request.Request(BASE + path, data=data,
                                 headers={"Content-Type": "application/json"}, method="POST")
    return urllib.request.urlopen(req, timeout=timeout)


def want(cond, msg):
    if not cond:
        raise AssertionError(msg)


# ---------- 静态页面 ----------
def t_index():
    r = get("/")
    body = r.read().decode("utf-8")
    want(r.status == 200, "状态 %s" % r.status)
    want("池鱼错题" in body, "首页没内容")


def t_phone():
    r = get("/phone")
    b = r.read().decode("utf-8")
    want("池鱼拍照" in b, "手机页异常")
    want("mediaDevices" in b, "缺相机逻辑")


def t_manifest():
    r = get("/phone/manifest.json")
    j = json.loads(r.read().decode())
    want(j.get("start_url") == "/phone", "manifest 异常")


def t_icon():
    r = get("/phone/icon.png")
    want(r.read()[:4] == b"\x89PNG", "图标不是 PNG")


def t_qr():
    r = get("/qr.png?text=abc")
    want(r.read()[:4] == b"\x89PNG", "二维码不是 PNG")


# ---------- 数据接口 ----------
def t_state():
    j = json.loads(get("/api/state").read().decode())
    for k in ("errors", "subjects", "total", "lan_ip"):
        want(k in j, "缺字段 " + k)
    want(isinstance(j["errors"], list), "errors 不是数组")


def t_notes():
    j = json.loads(get("/api/notes").read().decode())
    want("notes" in j and "total" in j, "notes 结构异常")


def t_pending():
    j = json.loads(get("/api/pending").read().decode())
    want("files" in j, "pending 结构异常")


def t_ai_cfg():
    j = json.loads(get("/api/ai/config").read().decode())
    want("model" in j, "缺 model")


def t_lan_info():
    j = json.loads(get("/lan/info").read().decode())
    want(j.get("ok") is True, "lan/info 异常")


# ---------- 写接口 ----------
created = {}


def t_create():
    body = {"subject": "自检", "original": "自检题目 ABC", "mistake": "自检错因",
            "idea": "自检理解", "answer": "自检答案"}
    j = json.loads(post("/api/create", body).read().decode())
    want(j.get("ok") is True, "create 失败")
    want(j.get("no", 0) >= 1, "no 异常")
    created["no"] = j["no"]


def find_created():
    j = json.loads(get("/api/state").read().decode())
    for e in j["errors"]:
        if e.get("subject") == "自检" and e.get("title") == "自检题目 ABC":
            return e
    return None


def t_update():
    e = find_created()
    want(e is not None, "找不到刚建的题")
    created["id"] = e["id"]
    post("/api/update", {"id": e["id"], "fields": {"status": "已解决", "mistake": "改过的错因"}})
    e2 = find_created()
    want(e2["status"] == "已解决", "状态没改")
    want(e2["mistake"] == "改过的错因", "错因没改")


def t_block():
    e = find_created()
    post("/api/block", {"id": e["id"], "wide": "half", "cols": 2, "hide": ["idea"]})
    e2 = find_created()
    want(e2["wide"] == "half", "wide 没存上")
    want(e2["cols"] == 2, "cols 没存上")
    want(e2["hide"] == ["idea"], "hide 没存上")
    post("/api/block", {"id": e["id"], "wide": "full", "cols": 1, "hide": []})


def t_cardheight():
    e = find_created()
    post("/api/cardheight", {"id": e["id"], "h": 80})
    e2 = find_created()
    want(abs((e2.get("block_h") or 0) - 80) < 0.2, "高度没存上")
    post("/api/cardheight", {"id": e["id"], "h": 0})


def t_printed():
    e = find_created()
    post("/api/printed", {"id": e["id"], "value": True})
    want(find_created()["printed"] is True, "已打印没存上")
    post("/api/printed", {"id": e["id"], "value": False})


def t_notes_add():
    post("/api/notes/add", {"subject": "自检", "content": "自检笔记 XYZ"})
    j = json.loads(get("/api/notes").read().decode())
    hit = [n for n in j["notes"] if n["content"] == "自检笔记 XYZ"]
    want(hit, "笔记没存上")
    created["note_id"] = hit[0]["id"]


def t_notes_del():
    post("/api/notes/delete", {"id": created.get("note_id")})
    j = json.loads(get("/api/notes").read().decode())
    want(not [n for n in j["notes"] if n["content"] == "自检笔记 XYZ"], "笔记没删掉")


def t_upload():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (120, 90), (240, 240, 240)).save(buf, "JPEG")
    req = urllib.request.Request(BASE + "/api/upload?name=t.jpg", data=buf.getvalue(), method="POST")
    j = json.loads(urllib.request.urlopen(req, timeout=20).read().decode())
    want(j.get("ok") and j.get("file"), "上传失败")
    created["file"] = j["file"]
    _UPLOADED.append(j["file"])
    r = get("/img/" + j["file"])
    want(r.read()[:2] == b"\xff\xd8", "图片读不回来")


# ---------- 导出 ----------
def t_preview():
    for mode in ("remind", "answer", "question"):
        for per in ("0", "2", "3"):
            r = get("/preview?mode=%s&per_page=%s&bind=20" % (mode, per))
            b = r.read().decode("utf-8")
            want("class='page'" in b, "%s/%s 没页面" % (mode, per))
            # 不能出现未格式化的占位符
            want("%(" not in b, "%s/%s CSS 占位符没替换" % (mode, per))


def t_pdf():
    r = get("/export/pdf?mode=remind&per_page=0&mark_printed=0", timeout=90)
    d = r.read()
    want(d[:4] == b"%PDF", "不是 PDF")
    want(len(d) > 20000, "PDF 太小")


def t_docx():
    r = get("/export/docx?mode=remind&per_page=0", timeout=90)
    d = r.read()
    want(d[:2] == b"PK", "不是 docx")


def t_archive():
    r = get("/api/export/archive", timeout=30)
    b = r.read().decode("utf-8")
    want("错题本档案" in b, "档案内容异常")


# ---------- 异常输入（不能把服务搞死） ----------
def t_bad_json():
    try:
        post("/api/create", raw=b"{not json")
    except urllib.error.HTTPError as e:
        want(e.code >= 400, "坏 JSON 应该报错")
    # 服务还活着
    j = json.loads(get("/api/state").read().decode())
    want("total" in j, "坏 JSON 后服务挂了")


def t_unknown_id():
    post("/api/update", {"id": "不存在", "fields": {"status": "已解决"}})
    post("/api/delete", {"id": "不存在"})
    post("/api/block", {"id": "不存在", "wide": "half"})
    j = json.loads(get("/api/state").read().decode())
    want("total" in j, "未知 id 后服务异常")


def t_404():
    try:
        get("/api/nope")
    except urllib.error.HTTPError as e:
        want(e.code == 404, "未知路径应该是 404")


def t_empty_create():
    try:
        j = json.loads(post("/api/create", {}).read().decode())
        want(j.get("ok") is False, "空创建应被拒绝")
    except Exception:
        pass  # 400 也是预期的拒绝


def t_cleanup():
    e = find_created()
    if e:
        post("/api/delete", {"id": e["id"]})
    j = json.loads(get("/api/state").read().decode())
    want(not [x for x in j["errors"] if x.get("subject") == "自检"], "自检数据没清干净")


tests = [
    ("首页", t_index), ("手机页", t_phone), ("manifest", t_manifest), ("图标", t_icon),
    ("二维码", t_qr), ("state", t_state), ("notes", t_notes), ("pending", t_pending),
    ("ai配置", t_ai_cfg), ("lan/info", t_lan_info),
    ("新建", t_create), ("更新", t_update), ("排版参数", t_block), ("高度", t_cardheight),
    ("已打印", t_printed), ("加笔记", t_notes_add), ("删笔记", t_notes_del), ("上传", t_upload),
    ("预览", t_preview), ("PDF", t_pdf), ("DOCX", t_docx), ("档案", t_archive),
    ("坏JSON", t_bad_json), ("未知id", t_unknown_id), ("404", t_404), ("空创建", t_empty_create),
    ("清理", t_cleanup),
]

for name, fn in tests:
    check(name, fn)

_cleanup_upload()
print("=" * 50)
print("通过 %d / %d" % (len(PASS), len(tests)))
if FAIL:
    print("失败：")
    for n, m in FAIL:
        print("  ✗", n, "->", m)
else:
    print("全部通过 ✅")
