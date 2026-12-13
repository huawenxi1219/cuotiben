# -*- coding: utf-8 -*-
"""数据健康检查：ID 唯一、题号唯一、图片无孤儿、JSON 可解析。"""
import glob
import io
import json
import os
import urllib.request
from collections import Counter

BASE = "http://127.0.0.1:8766"
DATA = r"C:\myapp\data"

st = json.loads(urllib.request.urlopen(BASE + "/api/state", timeout=20).read().decode())
errs = st["errors"]

problems = []

# 1) ID 唯一
ids = [e["id"] for e in errs]
dup_ids = [k for k, v in Counter(ids).items() if v > 1]
if dup_ids:
    problems.append("重复 id: %s" % dup_ids[:3])

# 2) 题号唯一（同一学科内）
per = {}
for e in errs:
    per.setdefault(e["subject"], []).append(e.get("code") or "")
for subj, codes in per.items():
    d = [k for k, v in Counter(codes).items() if v > 1]
    if d:
        problems.append("%s 重复题号: %s" % (subj, d[:3]))

# 3) 图片无孤儿
raw = []
p = os.path.join(DATA, "errors.jsonl")
for line in io.open(p, encoding="utf-8-sig"):
    line = line.strip()
    if line:
        raw.append(json.loads(line))
used = set()
for e in raw:
    for im in (e.get("images") or []):
        used.add(im)
    for arr in (e.get("field_images") or {}).values():
        for im in (arr or []):
            used.add(im)
files = set(os.path.basename(f) for f in glob.glob(os.path.join(DATA, "images", "*")))
orphan = files - used
missing = used - files
if orphan:
    problems.append("孤儿图片 %d 张（%s...）" % (len(orphan), sorted(orphan)[:2]))
if missing:
    problems.append("引用了不存在的图片 %d 张" % len(missing))

# 4) 引用的图片都能用
for im in list(used)[:5]:
    try:
        r = urllib.request.urlopen(BASE + "/img/" + im, timeout=10)
        r.read(100)
    except Exception as ex:
        problems.append("图片 %s 读不出来: %s" % (im, ex))

# 5) 笔记文件
try:
    j = json.loads(urllib.request.urlopen(BASE + "/api/notes", timeout=10).read().decode())
    if "notes" not in j:
        problems.append("notes 结构异常")
except Exception as ex:
    problems.append("notes 接口异常: %s" % ex)

# 6) 关键页面可访问
for path in ("/", "/m", "/phone", "/preview?mode=remind", "/api/state", "/api/pending"):
    try:
        r = urllib.request.urlopen(BASE + path, timeout=30)
        if r.status != 200:
            problems.append("%s 状态 %s" % (path, r.status))
    except Exception as ex:
        problems.append("%s 打不开: %s" % (path, ex))

print("错题 %d 条，学科 %s" % (len(errs), st["subjects"]))
print("图片文件 %d 张，被引用 %d 张" % (len(files), len(used)))
if problems:
    print("❌ 发现问题：")
    for x in problems:
        print("   -", x)
else:
    print("✅ 数据健康，无异常")
