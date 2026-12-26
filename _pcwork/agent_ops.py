# -*- coding: utf-8 -*-
"""智能体批量操作工具（池鱼错题 · PC 工作台 8766）

用法：
  python agent_ops.py pool [关键词]        # 看错题池（未入册）
  python agent_ops.py pages [页码/学科]     # 看电子错题本
  python agent_ops.py new 数学-001 数学-002  # 清空草稿并从错题池按题号取题加入本页
  python agent_ops.py add 数学-003          # 往当前草稿继续加
  python agent_ops.py save                  # 只保存到电子错题本（不打印）
  python agent_ops.py print                 # 保存并打印当前草稿
  python agent_ops.py print-page A01        # 打印电子错题本里的某一页
"""
import sys, json, urllib.request, urllib.parse

BASE = "http://127.0.0.1:8766"


def _get(path):
    return json.loads(urllib.request.urlopen(BASE + path, timeout=30).read().decode())


def _post(path, obj):
    req = urllib.request.Request(BASE + path, data=json.dumps(obj).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        return json.loads(urllib.request.urlopen(req, timeout=300).read().decode())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except BaseException:
            return {"ok": False, "error": "HTTP %d" % e.code}


def _errors():
    return _get("/api/state")["errors"]


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return
    cmd = args[0]
    if cmd == "pool":
        kw = (args[1] if len(args) > 1 else "").lower()
        rows = [e for e in _errors() if not e.get("page_code")]
        if kw:
            rows = [e for e in rows if kw in json.dumps(e, ensure_ascii=False).lower()]
        for e in rows:
            print(e["code"], "|", e["id"], "|", (e.get("title") or "").replace("\n", " ")[:50])
        print("共", len(rows), "道未入册")
    elif cmd == "pages":
        kw = (args[1] if len(args) > 1 else "").lower()
        pages = _get("/api/pages")["pages"]
        if kw:
            pages = [p for p in pages if kw in (p.get("code") or "").lower() or kw in (p.get("subject") or "")]
        for p in pages:
            print(p["code"], "|", p.get("subject", ""), "|", p.get("count", 0), "题 | 已打印", p.get("printed", 0), "次 | 最近", p.get("last_printed") or "—")
        print("共", len(pages), "页")
    elif cmd in ("new", "add"):
        errs = _errors()
        by_code = {e["code"]: e for e in errs}
        if cmd == "new":
            _post("/api/page/clear", {})
        for code in args[1:]:
            e = by_code.get(code)
            if not e:
                print("找不到题号:", code)
                continue
            r = _post("/api/page/add", {"id": e["id"]})
            print(("+" if r.get("ok") else "!"), code, r.get("error") or ("当前页 " + str(r.get("code")) + " · " + str(r.get("count")) + " 题"))
    elif cmd == "save":
        r = _post("/api/page/print", {"dry": True})
        print(json.dumps({k: r.get(k) for k in ("ok", "code", "count", "dry", "error")}, ensure_ascii=False))
    elif cmd == "print":
        r = _post("/api/page/print", {})
        print(json.dumps({k: r.get(k) for k in ("ok", "code", "pages", "error")}, ensure_ascii=False))
    elif cmd == "print-page" and len(args) > 1:
        r = _post("/api/page/reprint", {"code": args[1].upper()})
        print(json.dumps({k: r.get(k) for k in ("ok", "code", "pages", "error")}, ensure_ascii=False))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
