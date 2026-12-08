#!/usr/bin/env python3
"""HotShop 网关登录拿 token——演示页/看板页/网关冒烟都用它。

链路（源自 shopBusiness/lib/data/service/user_service.g.dart，retrofit 生成件即真实接口）：
  1) POST /commom-center/message/sendPhoneCode  body={phone, platformId:10, captchaId:"1"}   → 发短信
  2) POST /user/user/login                      body={phone, code, platformId:10, captcha:"1", captchaId:"1"}
     → 信封 {code,success,msg,data}，成功 code==200，token=data.accessToken
  3) 之后所有请求带请求头 token: <accessToken> + X-PlatformId: 10（App dio 拦截器同款）

环境差异：
  · prod 必须真短信：发验证码 → 手工输入。
  · dev/uat 不发短信——测试环境有万能验证码 999199（2026-12-08 Harvey 口径），脚本直接带码登录；
    万能码哪天变了用 --sms-code 覆盖。

执行（纯标准库，任意目录 python3 直接跑）：
  python3 src/main/hotmaxx/工具/get_prod_token.py --phone 19864043705 --env dev      # 测试网关：万能码直登
  python3 src/main/hotmaxx/工具/get_prod_token.py --phone 15735182320                # 线上：发短信→输验证码
  python3 src/main/hotmaxx/工具/get_prod_token.py --phone 15735182320 --verify       # 拿到后顺手验 /agent/repair 全链路
  python3 src/main/hotmaxx/工具/get_prod_token.py --phone 15735182320 --verify --store-no 10815

拿到 token 后：
  · 演示页/看板页：数据源切对应网关，把 token 粘进 token 输入框（页面自己存 localStorage）。
  · curl：token: <token> + X-PlatformId: 10 两个头带上即可。
  · --verify 会真建一个会话（不建单）并立刻 abandon 掉，等同上线待办 §5 的三条验证。
"""
from __future__ import annotations

import argparse
import json
import ssl
import sys
import urllib.error
import urllib.request

GATEWAYS = {
    "prod": "https://gateway.hotmaxx.cn",
    "uat": "https://gateway-uat.hotmaxx.cn",
    "dev": "https://gateway-dev.hotmaxx.cn",
}
PLATFORM_ID = 10          # shopBusiness http_config.dart 写死
DEV_UNIVERSAL_CODE = "999199"   # 测试网关万能验证码（不走短信）


def _post(base: str, path: str, body: dict, headers: dict | None = None,
          timeout: int = 20) -> dict:
    """POST JSON。绕开系统代理（内网域名曾经被代理坑过）。"""
    req = urllib.request.Request(
        f"{base}{path}",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "X-PlatformId": str(PLATFORM_ID),
                 **(headers or {})},
        method="POST",
    )
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        print(f"[FAIL] HTTP {e.code} {path}\n{raw[:500]}")
        sys.exit(1)
    except Exception as e:  # noqa: BLE001 —— 网络层错误原样点名
        print(f"[FAIL] {path} 请求异常：{e}")
        sys.exit(1)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        print(f"[FAIL] {path} 回的不是 JSON（多半是网关没登记这条路由）：\n{raw[:500]}")
        sys.exit(1)


def main() -> None:
    ap = argparse.ArgumentParser(description="HotShop 网关登录拿 token")
    ap.add_argument("--phone", help="11 位手机号（不传则交互输入）")
    ap.add_argument("--env", choices=list(GATEWAYS), default="prod",
                    help="目标网关，默认 prod")
    ap.add_argument("--sms-code", help="验证码。dev/uat 默认用测试万能码 999199 不发短信；prod 走真短信，此参数忽略")
    ap.add_argument("--verify", action="store_true",
                    help="拿到 token 后建一个会话并 abandon，验网关→Java→Agent 链路")
    ap.add_argument("--store-no", default="10815", help="--verify 用的门店号")
    args = ap.parse_args()

    phone = (args.phone or input("手机号：").strip()).replace(" ", "")
    if not (phone.isdigit() and len(phone) == 11 and phone.startswith("1")):
        print(f"[FAIL] 手机号不像样：{phone!r}")
        sys.exit(1)
    base = GATEWAYS[args.env]

    if args.env == "prod":
        print(f"[1/3] 向 {base}（prod）发短信 → {phone}")
        sent = _post(base, "/commom-center/message/sendPhoneCode",
                     {"phone": phone, "platformId": PLATFORM_ID,
                      "captchaId": "1"})
        if sent.get("code") != 200:
            print(f"[FAIL] sendPhoneCode 业务失败 code={sent.get('code')} msg={sent.get('msg')!r}")
            sys.exit(1)
        print(f"[OK] 短信已发（回包 msg={sent.get('msg')!r}），填 App 短信里的验证码")
        code = input("验证码：").strip()
    else:
        code = args.sms_code or DEV_UNIVERSAL_CODE
        src = "（--sms-code 指定）" if args.sms_code else "（测试万能码，变了用 --sms-code 指定）"
        print(f"[1/3] {base}（{args.env}）测试网关不走短信，直接带验证码 {code} {src}")

    login = _post(base, "/user/user/login",
                  {"phone": phone, "code": code,
                   "platformId": PLATFORM_ID,
                   "captcha": "1", "captchaId": "1"})
    if login.get("code") != 200:
        hint = "（万能码可能变了，用 --sms-code 指定；或这个手机号在测试库不存在）" if args.env != "prod" else ""
        print(f"[FAIL] user/login 业务失败 code={login.get('code')} msg={login.get('msg')!r}{hint}")
        sys.exit(1)
    data = login.get("data") or {}
    token = data.get("accessToken")
    if not token:
        print(f"[FAIL] 登录成功但没拿到 accessToken：data={json.dumps(data, ensure_ascii=False)[:300]}")
        sys.exit(1)

    print(f"[2/3] 登录成功：{data.get('real_name') or ''} {phone}"
          + (f"，token 有效期 assessExpire={data['assessExpire']}" if data.get("assessExpire") else ""))
    print("-----TOKEN-----")
    print(token)
    print("-----TOKEN-----")

    if not args.verify:
        print(f"[3/3] 完成。演示页数据源切「{'线上网关' if args.env == 'prod' else args.env + ' 网关'}」后把上面 token 粘进 token 框；"
              f"curl 记得带头 token + X-PlatformId: {PLATFORM_ID}。")
        return

    print(f"[3/3] 验证 /agent/repair 链路（建会话→查询→abandon，不建单，门店 {args.store_no}）")
    headers = {"token": token}
    r1 = _post(base, "/agent/repair/v1/sessions",
               {"store_no": args.store_no}, headers=headers)
    if r1.get("code") != 200:
        print(f"[FAIL] POST /agent/repair/v1/sessions 业务失败 code={r1.get('code')} msg={r1.get('msg')!r}")
        sys.exit(1)
    sid = (r1.get("data") or {}).get("session_id")
    print(f"[OK] 建会话：{json.dumps(r1.get('data'), ensure_ascii=False)[:200]}")
    if sid:
        r2 = _post(base, f"/agent/repair/v1/sessions/{sid}",
                   {}, headers=headers)
        if r2.get("code") != 200:
            print(f"[FAIL] 会话查询失败 code={r2.get('code')} msg={r2.get('msg')!r}")
            sys.exit(1)
        print(f"[OK] 会话查询：{json.dumps(r2.get('data'), ensure_ascii=False)[:200]}")
        r3 = _post(base, f"/agent/repair/v1/sessions/{sid}/exit",
                   {"mode": "abandon"}, headers=headers)
        if r3.get("code") != 200:
            print(f"[FAIL] exit 失败 code={r3.get('code')} msg={r3.get('msg')!r}")
            sys.exit(1)
        print(f"[OK] 会话已 abandon：msg={r3.get('msg')!r}")
    print("三条全过 = 网关→ai-middle→Agent 全线通，可以上演示页了。")


if __name__ == "__main__":
    main()
