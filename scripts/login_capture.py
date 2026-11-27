# -*- coding: utf-8 -*-
"""打开真实浏览器，用户自己走完「统一认证 → 智慧情缘 → 智慧教育平台 → 课程平台」，
脚本在旁边等，一旦课程平台的会话出现就取下来写进 config.json。

用法：
    python login_capture.py                 # 在当前目录生成 config.json
    python login_capture.py --workdir <crawl_dir>
    python login_capture.py --timeout 600   # 等登录的秒数
    python login_capture.py --relogin       # 忽略已保存的登录态，强制重登
    python login_capture.py --selftest      # 注入假 token，只验证链路

为什么要走统一认证：课程平台自己的登录页（6440/coursePlatform/#/login）走不通，
账号是在 sso.hubu.edu.cn 认证的，认证后回到 one.hubu.edu.cn（智慧情缘），
再从里面的入口进「智慧教育平台」→「课程平台」。只有到了课程平台，
浏览器里才会出现可用的 course_token。
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

SSO_URL = ("https://sso.hubu.edu.cn/lyuapServer/login"
           "?service=https://one.hubu.edu.cn/shiro-cas")

STAGE_NAMES = [
    ("sso.hubu.edu.cn", "统一身份认证页：请在这里登录（切「账号登录」输学号密码，或微信扫码）"),
    ("one.hubu.edu.cn", "已登录「智慧情缘」：请点【智慧教育平台】→ 再点【课程平台】"),
    ("zhjs.hubu.edu.cn", "已进入课程平台：正在确认登录态 …"),
]


def log(*a):
    print(*a, flush=True)


def stage_of(url):
    for host, tip in STAGE_NAMES:
        if host in url:
            return tip
    return ""


def dump_cfg(workdir, token, cookie_str):
    p = workdir / "config.json"
    old = {}
    if p.exists():
        try:
            old = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            old = {}
    old.update({"course_token": token, "cookie": cookie_str})
    p.write_text(json.dumps(old, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def verify(workdir, token, cookie_str):
    """用候选登录态调一次课程接口。True / False / None（无法验证）。"""
    sys.path.insert(0, str(workdir))
    os.chdir(workdir)
    try:
        import importlib
        import hubu_export as H
    except ImportError:
        return None, "当前目录没有 hubu_export.py，跳过接口验证"
    importlib.reload(H)
    H.TOKEN = token
    H.COOKIE = cookie_str
    try:
        terms = H.api("/cp/course/getTimeList", {}) or []
        return True, "学期 %d 个" % (len(terms) if isinstance(terms, list) else 0)
    except Exception as e:
        return False, str(e)[:120]


def candidates(ctx):
    """收集所有候选 course_token（不同域下可能同名）。"""
    out = []
    try:
        for c in ctx.cookies():
            if c["name"].lower() == "course_token" and c.get("value"):
                out.append((c["value"], c.get("domain", "")))
    except Exception:
        pass
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", default=".")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--relogin", action="store_true")
    ap.add_argument("--selftest", action="store_true",
                    help="注入假登录态，只验证「检测→写盘→校验」链路，不等待真实登录")
    ap.add_argument("--url", default=SSO_URL)
    a = ap.parse_args()

    workdir = Path(a.workdir).resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    profile = workdir / ".browser"

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        log("未安装 playwright。先执行：")
        log("  pip install playwright && python -m playwright install chromium")
        return 2

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(profile),
            headless=False,
            no_viewport=True,
            args=["--start-maximized", "--window-position=120,60"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.bring_to_front()
        except Exception:
            pass

        def on_page(pg):
            try:
                log("  [新标签] %s" % pg.url[:90])
            except Exception:
                pass

        try:
            ctx.on("page", on_page)
        except Exception:
            pass

        if a.selftest:
            ctx.add_cookies([
                {"name": "course_token", "value": "SELFTEST_" + "0" * 24,
                 "domain": "zhjs.hubu.edu.cn", "path": "/"},
                {"name": "JSESSIONID", "value": "SELFTEST_SESSION",
                 "domain": "zhjs.hubu.edu.cn", "path": "/"},
            ])
            log("[自检] 已注入假 course_token，只验证检测与写盘；接口校验预期失败。")
        else:
            if a.relogin:
                try:
                    ctx.clear_cookies()
                except Exception:
                    pass
            try:
                page.goto(a.url, timeout=60000)
            except Exception as e:
                log("打开登录页失败：", str(e)[:160])
                ctx.close()
                return 3

            log("")
            log("=" * 66)
            log("  在刚弹出的浏览器窗口里，按这个顺序走一遍：")
            log("    ① 登录统一身份认证（学号/密码，先切「账号登录」，或微信扫码）")
            log("    ② 进「智慧情缘」后，点【智慧教育平台】")
            log("    ③ 再点【课程平台】，进到能看到「我的课程」的页面")
            log("  ——账号密码由你自己输入，脚本不接触、不保存。")
            log("  ——到了课程平台，脚本自动收尾并关掉窗口。")
            log("  最长等 %d 秒；不想登了直接关掉窗口即可。" % a.timeout)
            log("=" * 66)
            log("")

        deadline = time.time() + a.timeout
        tried = set()
        ok, detail, used = False, "", None
        last_stage = ""
        tick = 0

        while time.time() < deadline:
            try:
                cur = page.url
            except Exception:
                log("浏览器窗口已关闭，退出。")
                return 4

            tip = stage_of(cur)
            if tip and tip != last_stage:
                log("  ▸ " + tip)
                last_stage = tip

            for val, dom in candidates(ctx):
                if val in tried:
                    continue
                tried.add(val)
                cks = {}
                try:
                    cks = {c["name"]: c["value"] for c in ctx.cookies()}
                except Exception:
                    pass
                cookie_str = "; ".join("%s=%s" % (k, v) for k, v in cks.items())
                log("  发现候选登录态（域 %s），正在校验 …" % (dom or "?"))
                r, msg = verify(workdir, val, cookie_str)
                if a.selftest:
                    # 自检只证明「检测 → 写盘」这一段，接口必然拒绝假 token
                    ok, detail, used = False, "自检模式：接口预期拒绝", (val, cookie_str)
                    break
                if r is True:
                    ok, detail, used = True, msg, (val, cookie_str)
                    break
                if r is None:
                    ok, detail, used = None, msg, (val, cookie_str)
                    break
                log("    不可用：" + msg)
            if used:
                break

            tick += 1
            if tick % 10 == 0:
                log("  [等待 %3ds] %s" % (int(a.timeout - (deadline - time.time())), cur[:78]))

            try:
                page.wait_for_timeout(1400)
            except Exception:
                log("浏览器窗口已关闭，退出。")
                return 4

        if not used:
            log("等待超时，没有拿到可用的课程平台登录态。")
            try:
                shot = workdir / "login_fail.png"
                page.screenshot(path=str(shot))
                log("已截图：%s" % shot)
                log("最后页面：%s" % page.url)
                log("停在统一认证页 → 还没登录；停在智慧情缘 → 还没点进课程平台。")
            except Exception:
                pass
            ctx.close()
            return 5

        token, cookie_str = used
        path = dump_cfg(workdir, token, cookie_str)
        if ok is True:
            log("✔ 登录态可用（%s）" % detail)
        else:
            log("✔ 已捕获登录态并写入（%s）" % detail)
        log("✔ config.json：%s" % path)
        log("  token 长度 %d，Cookie 项 %d 个（值不回显）" % (len(token), len(cookie_str.split("; "))))

        try:
            ctx.close()
        except Exception:
            pass
        return 0 if ok is not False else 6


if __name__ == "__main__":
    sys.exit(main())
