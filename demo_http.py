"""对运行中的 HTTP 服务做端到端演示（设计页 + 安装单页）。

用法：python3 demo_http.py
依赖标准库 urllib，服务由 wsgi/gunicorn 同样的 app 对象提供。
"""
import json
import re
import sys
import urllib.parse
import urllib.request
from html.parser import HTMLParser

BASE = "http://127.0.0.1:8000"

# 带 cookie 的 opener：flash 消息存在 session cookie 里，跳转后才能读到
_COOKIE = urllib.request.HTTPCookieProcessor()
_OPENER = urllib.request.build_opener(_COOKIE)


class FormParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fields = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "input" and a.get("name"):
            self.fields.append((a["name"], a.get("value", "")))
        if tag == "select" and a.get("name"):
            self._select = a["name"]
        if tag == "option" and getattr(self, "_select", None):
            if a.get("value") is not None:
                self.fields.append((self._select, a["value"]))

    def handle_endtag(self, tag):
        if tag == "select":
            self._select = None


def get(path):
    with _OPENER.open(BASE + path) as r:
        return r.read().decode()


def post(path, data):
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(BASE + path, data=body)
    return _OPENER.open(req).read().decode()


def design_form():
    page = get("/design")
    p = FormParser()
    p.feed(page)
    data = {}
    for k, v in p.fields:
        data.setdefault(k, v)
    return data


def card(body, rid):
    m = re.search(r'<article class="rod-card[^"]*">\s*<header[^>]*>\s*<h2>杆「%s」.*?</article>'
                  % re.escape(rid), body, re.S)
    return m.group(0) if m else ""


def main():
    print("== 初始安装单 ==")
    plan = get("/plan")
    uids = dict(re.findall(r'action="/actual/([^"]+)"[^>]*>\s*'
                           r'<input type="hidden" name="rod_uid" value="(u[a-f0-9]{12})"',
                           plan))
    # 上面的正则要求相邻，改用逐卡片解析
    uids = {}
    for rid in ("T", "L", "R"):
        c = card(plan, rid)
        m = re.search(r'name="rod_uid" value="(u[a-f0-9]{12})"', c)
        uids[rid] = m.group(1)
    print("杆 uid：", json.dumps(uids, ensure_ascii=False))

    print("\n== 1) R 登记 A 型@-50；L 确认不加配重 ==")
    post("/actual/R", {"rod_uid": uids["R"], "choice": "weight",
                       "weight_type": "0", "hole_pos": "-50"})
    post("/actual/L", {"rod_uid": uids["L"], "choice": "none"})
    body = get("/plan")
    print("  库存占用行：", [s for s in re.findall(r"实挂已占 \d 枚", body)])

    print("\n== 2) 设计页互换 L、R 编号（挂点引用同步互换）==")
    form = design_form()
    # 找编号字段
    id_fields = {v: k for k, v in form.items() if k.endswith("-id")}
    form[id_fields["L"]], form[id_fields["R"]] = "R", "L"
    for k, v in list(form.items()):
        if k.endswith("-child_id"):
            form[k] = {"L": "R", "R": "L"}.get(v, v)
    body = post("/design", form)
    assert "设计数据有误" not in body, "设计保存被校验拦截"
    cL, cR = card(body, "L"), card(body, "R")
    print("  现编号 L（原 R 杆）含已登记实挂 A@-50：",
          ("已登记实挂" in cL and "-50" in cL))
    print("  现编号 R（原 L 杆）含已确认不加配重：",
          ("已确认" in cR and "不加配重" in cR))
    print("  库存仍占 1 枚 A：", "实挂已占 1 枚" in body)

    print("\n== 3) 旧安装单迟到提交（URL 还是旧编号 R，带原 uid token）==")
    b = post("/actual/R/revoke", {"rod_uid": uids["L"]})
    print("  提示旧单并定位现编号：", ("旧安装单" in b and "R”" in b or "R」" in b))

    print("\n== 4) 已删除杆的旧单提交 -> 拒绝并提示刷新，记录保留 ==")
    b = post("/actual/GONE", {"rod_uid": "udeadbeefdead", "choice": "none"})
    print("  刷新提示+记录保留：", ("请刷新" in b and "已保留" in b))

    print("\n演示完成。")


if __name__ == "__main__":
    main()
