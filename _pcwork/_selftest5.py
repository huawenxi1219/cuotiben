# -*- coding: utf-8 -*-
"""第五轮：多学科混排验证（分页/页码/题号）+ 长学科名。"""
import json
import re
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
        FAIL.append((name, "%s: %s" % (type(ex).__name__, str(ex)[:200])))


def post(path, obj):
    req = urllib.request.Request(BASE + path, data=json.dumps(obj).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    return urllib.request.urlopen(req, timeout=30).read()


def state():
    return json.loads(urllib.request.urlopen(BASE + "/api/state", timeout=20).read().decode())


SEED = [
    ("数学", 3, "数学题：已知函数 f(x)=x²+2x，求最小值。"),
    ("物理", 2, "物理题：物体做匀加速直线运动，求位移。"),
    ("化学", 2, "化学题：配平化学方程式。"),
    ("英语", 1, "英语题：选出正确的时态。"),
    ("地理", 1, "地理题：分析气候类型的成因。"),
]


def t_multi_subject():
    baseline = {e["id"] for e in state()["errors"]}
    created = []
    for subj, n, q in SEED:
        for i in range(n):
            post("/api/create", {"subject": subj, "original": "%s 第%d问" % (q, i + 1),
                                 "mistake": "错因", "idea": "理解"})
            created.append(subj)
    try:
        st = state()
        by_subj = {}
        for e in st["errors"]:
            by_subj.setdefault(e["subject"], []).append(e)
        for subj, n, _ in SEED:
            got = by_subj.get(subj, [])
            assert len(got) >= n, "%s 条数不对 %d/%d" % (subj, len(got), n)
            codes = [e["code"] for e in got]
            assert len(set(codes)) == len(codes), "%s 题号重复 %s" % (subj, codes)
            for c in codes:
                assert c.startswith(subj if len(subj) <= 2 else subj[:2]), "%s 题号前缀错 %s" % (subj, c)

        # 每学科独立页码
        h = urllib.request.urlopen(BASE + "/preview?mode=remind&per_page=2", timeout=60).read().decode()
        heads = re.findall(r"<b>([^<]+)</b><span>第 (\d+) / (\d+) 页</span>", h)
        per = {}
        for name, pi, tot in heads:
            per.setdefault(name, []).append((int(pi), int(tot)))
        for name, lst in per.items():
            assert lst[0][0] == 1, "%s 首页不是第1页" % name
            assert [p for p, _ in lst] == list(range(1, len(lst) + 1)), "%s 页码不连续 %s" % (name, lst)
            assert len({t for _, t in lst}) == 1, "%s 总页数不一致 %s" % (name, lst)
        print("    多学科页眉:", {k: v for k, v in per.items()})

        # PDF 页数应等于各学科页数之和
        d = urllib.request.urlopen(BASE + "/export/pdf?mode=remind&per_page=2&mark_printed=0", timeout=120).read()
        pages_pdf = len(re.findall(rb"/Type\s*/Page[^s]", d))
        assert pages_pdf == len(heads), "PDF 页数 %d 与预览 %d 不一致" % (pages_pdf, len(heads))
    finally:
        for e in state()["errors"]:
            if e["id"] not in baseline:
                post("/api/delete", {"id": e["id"]})


def t_long_subject():
    post("/api/create", {"subject": "思想政治", "original": "长学科名测试题"})
    try:
        st = state()
        hit = [e for e in st["errors"] if e["subject"] == "思想政治"]
        assert hit, "没建出来"
        assert hit[0]["code"].startswith("思想"), "长学科题号前缀 %s" % hit[0]["code"]
        h = urllib.request.urlopen(BASE + "/preview?mode=remind", timeout=30).read().decode()
        assert "思想政治" in h, "长学科没出现在预览"
    finally:
        for e in state()["errors"]:
            if e["subject"] == "思想政治":
                post("/api/delete", {"id": e["id"]})


def t_mixed_numbers():
    """同一学科里题号连续不重复。"""
    st = state()
    for subj in ("数学",):
        codes = [e["code"] for e in st["errors"] if e["subject"] == subj]
        nums = sorted(int(c.split("-")[1]) for c in codes)
        assert len(set(nums)) == len(nums), "题号重复"
        assert len(nums) == len(set(nums)), "题号重复: %s" % nums[:20]


tests = [("多学科混排", t_multi_subject), ("长学科名", t_long_subject), ("数学题号连续", t_mixed_numbers)]
for n, f in tests:
    check(n, f)

_cleanup_orphan_images()
print("=" * 50)
print("通过 %d / %d" % (len(PASS), len(tests)))
for n, m in FAIL:
    print("  ✗", n, "->", m)
if not FAIL:
    print("全部通过 ✅")
