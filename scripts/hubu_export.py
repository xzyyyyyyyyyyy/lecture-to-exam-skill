#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
湖北大学课程平台 批量导出工具

用途：导出自己已修课程的全部录播视频文字（字幕 / 实时讲义 / PPT 时间点），
     并可选批量下载视频文件，供后续用 AI 梳理知识点。

数据源（均为平台页面自身调用的官方接口，仅读取自己有权访问的数据）：
  学期列表      POST /cp/course/getTimeList
  课程列表      POST /cp/course/getCourseList
  视频列表      POST /cp/courseInfo/ResourceList
  字幕(VTT)     POST /cp/courseInfo/getSubtitleFile          {rpId, type:"vtt"}
  实时讲义      POST /cp/courseInfo/video/queryHandoutByInfoId {id, userId}
  PPT/知识点    POST /cp/courseInfo/video/queryCourseVideoZsdList {rpId}
  AI 视频片段   POST /cp/courseInfo/video/queryCourseVideoCutList {rpId}
  视频下载地址  POST /cp/courseInfo/video/getVideoDownloadUrl     {id, userId}
  讲义下载地址  POST /cp/courseInfo/video/queryHandoutDownloadUrl

登录态：浏览器 Cookie 里的 course_token 作为请求头 X-Token，
       同时必须带上 JSESSIONID 会话 Cookie（实测缺少它服务端仍判定未登录）。
       通过环境变量 HUBU_TOKEN / HUBU_COOKIE 或同目录 config.json 提供，
       不会写进任何输出文件。config.json 支持字段：
         course_token  必填
         cookie        完整 Cookie 串（推荐，也可用 jsessionid 自动拼装）

实际情况：这些录播课平台侧字幕状态均为「未转写」，PPT 知识点 / AI 片段也为空。
平台提供 transferSubtitleByRpId 接口可提交云端字幕转写任务，因此采用两段式：
  1) submit  提交转写任务（云端排队，不需要下载视频）
  2) text    收集已生成的字幕，输出带时间戳的逐字稿
若仍需要视频文件，用 download 单独下载。

用法：
  python hubu_export.py courses                # 列出课程
  python hubu_export.py videos                 # 列出全部录播视频
  python hubu_export.py submit --limit 10      # 提交前 10 个视频的字幕转写
  python hubu_export.py text                   # 收集已完成字幕 -> out/transcripts/
  python hubu_export.py download --camera 老师 --limit 1   # 下载视频文件 -> videos/
  python hubu_export.py all                    # courses + videos + text
  可选参数： --limit N      只处理前 N 个视频（先小批量试跑）
             --camera X     下载机位：老师 / 学生 / 课件 / all（默认 老师）
             --force        忽略已有结果重新抓取
             --token X      直接传入 token（会留在命令历史里，不推荐）

注意：平台在播放页提示「内部资料，请勿外传」，导出内容请仅用于个人学习，勿公开传播。
      脚本单线程 + 每次请求间隔 0.25s，避免给学校服务器造成压力。
"""

import argparse
import json
import os
import re
import ssl
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

BASE = "https://zhjs.hubu.edu.cn:6440"
ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"
VIDEO_DIR = ROOT / "videos"
STATE_FILE = OUT / "state.json"
TOKEN = ""
COOKIE = ""
DELAY = 0.25

CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE


class ApiError(Exception):
    pass


def log(*a):
    print(*a, flush=True)


def load_token(cli_token=None):
    global TOKEN, COOKIE
    cfg = {}
    cfgp = ROOT / "config.json"
    if cfgp.exists():
        try:
            cfg = json.loads(cfgp.read_text(encoding="utf-8"))
        except Exception as e:
            log("读取 config.json 失败:", e)
    TOKEN = (cli_token or os.environ.get("HUBU_TOKEN") or cfg.get("course_token") or "").strip()
    COOKIE = (os.environ.get("HUBU_COOKIE") or cfg.get("cookie") or "").strip()
    if not COOKIE and TOKEN:
        js = (cfg.get("jsessionid") or "").strip()
        COOKIE = ("JSESSIONID=%s; " % js if js else "") + "course_token=" + TOKEN
    if not TOKEN and COOKIE:
        # 用户只贴一整行 Cookie 时，自动从中取出 course_token 作为 X-Token
        m = re.search(r"course_token=([^;]+)", COOKIE)
        if m:
            TOKEN = m.group(1).strip()
    if not TOKEN:
        log("=" * 70)
        log("缺少登录态 course_token。")
        log("请按以下任一方式提供：")
        log('  1) 设置环境变量： set HUBU_TOKEN=你的course_token')
        log('  2) 在 %s 写入 {"course_token":"...", "cookie":"JSESSIONID=...; course_token=..."}' % (ROOT / "config.json"))
        log("=" * 70)
        sys.exit(2)
    return TOKEN


def api(path, payload=None, method="POST", timeout=90):
    """调用平台接口，返回业务 data 部分。"""
    time.sleep(DELAY)
    data = json.dumps(payload if payload is not None else {}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        BASE + path,
        data=data if method == "POST" else None,
        method=method,
        headers={
            "Content-Type": "application/json;charset=UTF-8",
            "Accept": "application/json, text/plain, */*",
            "X-Token": TOKEN,
            "Cookie": COOKIE,
            "Origin": BASE,
            "Referer": BASE + "/coursePlatform/",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        },
    )
    try:
        with urllib.request.urlopen(req, context=CTX, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise ApiError("%s -> HTTP %s: %s" % (path, e.code, e.read()[:300].decode("utf-8", "replace")))
    except Exception as e:
        raise ApiError("%s -> %s" % (path, e))
    try:
        j = json.loads(raw)
    except Exception:
        raise ApiError("%s 返回非 JSON: %s" % (path, raw[:200]))
    meta = j.get("meta") or {}
    if meta.get("success") is False:
        raise ApiError("%s -> [%s] %s" % (path, meta.get("code"), meta.get("message")))
    return j.get("data")


def safe_name(s, maxlen=80):
    s = str(s or "").strip()
    s = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", s)
    s = re.sub(r"\s+", " ", s).strip(" .")
    return (s[:maxlen] or "untitled")


def pick(d, *keys, default=""):
    if not isinstance(d, dict):
        return default
    for k in keys:
        v = d.get(k)
        if v not in (None, "", [], {}):
            return v
    return default


def load_json(p, default):
    if Path(p).exists():
        try:
            return json.loads(Path(p).read_text(encoding="utf-8"))
        except Exception:
            return default
    return default


def save_json(p, obj):
    Path(p).parent.mkdir(parents=True, exist_ok=True)
    Path(p).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- 采集清单

def cmd_courses(args):
    OUT.mkdir(parents=True, exist_ok=True)
    terms = []
    for payload in ({}, {"xqCode": ""}, {"page": 1, "pageSize": 999}):
        try:
            terms = api("/cp/course/getTimeList", payload) or []
            if terms:
                break
        except ApiError as e:
            log("  学期接口尝试失败:", e)
    if isinstance(terms, dict):
        terms = terms.get("list") or terms.get("rows") or []
    log("学期数:", len(terms) if isinstance(terms, list) else "?")
    save_json(OUT / "terms.json", terms)

    all_courses = []
    term_list = terms if isinstance(terms, list) and terms else [{}]
    for t in term_list:
        xq = pick(t, "xqCode", "xq_code", "XQ_CODE", "code", default="")
        name = pick(t, "CNAME", "cname", "name", "xqName", default=str(xq or "全部"))
        try:
            cs = api("/cp/course/getCourseList", {"xqCode": xq, "searchName": ""}) or []
        except ApiError as e:
            log("  课程列表失败 [%s]: %s" % (name, e))
            continue
        if isinstance(cs, dict):
            cs = cs.get("list") or cs.get("rows") or cs.get("records") or []
        for c in cs:
            if isinstance(c, dict):
                c = dict(c)
                c.setdefault("_term", name)
                c.setdefault("xq_code", xq)
                all_courses.append(c)
        log("  学期 %-16s -> %d 门课程" % (name, len(cs)))

    # 去重（同一门课可能在多个学期出现）
    seen, uniq = set(), []
    for c in all_courses:
        key = (str(pick(c, "course_num", "courseCode", "id")), str(pick(c, "fz_id")), str(pick(c, "xq_code")))
        if key not in seen:
            seen.add(key)
            uniq.append(c)
    save_json(OUT / "courses.json", uniq)
    log("\n共 %d 门课程（已去重），清单: %s" % (len(uniq), OUT / "courses.json"))
    for i, c in enumerate(uniq, 1):
        log("  %2d. %-30s 编号=%s 课序号=%s 学期=%s" % (
            i, str(pick(c, "name", "courseName", "course_name", default="?")),
            pick(c, "course_num", "courseCode", "id"),
            pick(c, "fz_id"), pick(c, "xq_code", "_term")))
    return uniq


def cmd_videos(args):
    courses = load_json(OUT / "courses.json", None)
    if courses is None:
        courses = cmd_courses(args)
    videos = []
    for c in courses:
        cname = str(pick(c, "name", "courseName", "course_name", default="未命名课程"))
        payload = {
            "courseCode": pick(c, "course_num", "courseCode", "id"),
            "fz_id": pick(c, "fz_id"),
            "beginTime": "", "endTime": "",
            "xqCode": pick(c, "xq_code"),
            "page": 1, "pageSize": 9999,
        }
        try:
            r = api("/cp/courseInfo/ResourceList", payload) or {}
        except ApiError as e:
            log("  视频列表失败 [%s]: %s" % (cname, e))
            continue
        lst = r.get("list") or r.get("rows") or [] if isinstance(r, dict) else r
        for v in lst:
            if not isinstance(v, dict):
                continue
            v = dict(v)
            v["_course"] = cname
            v["_course_num"] = payload["courseCode"]
            v["_fz_id"] = payload["fz_id"]
            v["_xq_code"] = payload["xqCode"]
            videos.append(v)
        log("  %-28s -> %3d 个录播视频" % (cname[:28], len(lst)))
    save_json(OUT / "videos_latest.json", videos)

    # 增量模式：只把平台新增的课次追加到清单末尾，已有课次序号一律不动，
    # 避免新录播插到课程组前面导致历史笔记文件名与序号错位。
    if getattr(args, "append", False):
        old = load_json(OUT / "videos.json", []) or []
        old_ids = {str(pick(v, "rpId", "rp_id", "id")) for v in old}
        add = [v for v in videos if str(pick(v, "rpId", "rp_id", "id")) not in old_ids]
        # 平台返回是倒序，追加前按上课时间正序排，编号更好读
        add.sort(key=lambda v: (str(v.get("date_time") or ""), str(v.get("rpName") or "")))
        if getattr(args, "dry_run", False):
            log("\n[演练] 平台最新 %d 条，其中新增 %d 条，未写入清单：" % (len(videos), len(add)))
            for v in add:
                log("  + %-12s %s %s" % (v.get("_course"), v.get("date_time"), v.get("rpName")))
            return videos
        merged = old + add
        save_json(OUT / "videos.json", merged)
        log("\n增量追加 %d 条（旧 %d 条序号不变，新增从 %03d 开始），清单共 %d 条" % (
            len(add), len(old), len(old) + 1, len(merged)))
        for v in add:
            log("  + %-12s %s %s" % (v.get("_course"), v.get("date_time"), v.get("rpName")))
        return merged

    save_json(OUT / "videos.json", videos)
    log("\n共 %d 个视频，清单: %s" % (len(videos), OUT / "videos.json"))
    return videos


# ---------------------------------------------------------------- 文字解析

def parse_vtt(data):
    """把 getSubtitleFile 的返回解析成 [(时间戳, 文本), ...]"""
    arr = None
    if isinstance(data, dict):
        arr = data.get("data") or data.get("list") or data.get("subtitleList") or data.get("content")
    elif isinstance(data, list):
        arr = data
    elif isinstance(data, str):
        arr = data
    if isinstance(arr, str):
        # 有些版本直接返回 VTT 文本；也尝试按 JSON 再解一层
        try:
            maybe = json.loads(arr)
            if isinstance(maybe, (list, dict)):
                return parse_vtt(maybe)
        except Exception:
            pass
        arr = [ln for ln in arr.splitlines() if ln.strip()]
    if isinstance(arr, dict):
        arr = arr.get("data") or arr.get("list") or []
    if not isinstance(arr, list):
        return [], data

    items = []
    # 形式 A：扁平数组 [WEBVTT, "00:00:01 --> 00:00:03", "文字", "00:00:03 --> ...", "文字", ...]
    i = 0
    while i < len(arr):
        cur = arr[i]
        if isinstance(cur, str) and "-->" in cur and i + 1 < len(arr) and isinstance(arr[i + 1], str):
            items.append((cur.strip(), arr[i + 1].strip()))
            i += 2
            continue
        # 形式 B：对象数组
        if isinstance(cur, dict):
            ts = pick(cur, "timestamp", "time", "startTimeStr", default="")
            txt = pick(cur, "content", "text", "subtitle", default="")
            if txt:
                items.append((str(ts), str(txt)))
        i += 1
    return items, data


def ts_to_sec(ts):
    m = re.search(r"(\d{1,2}):(\d{2}):(\d{2})", str(ts))
    if m:
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
    m = re.search(r"(\d{1,2}):(\d{2})", str(ts))
    if m:
        return int(m.group(1)) * 60 + int(m.group(2))
    return -1


def hms(sec):
    if sec is None or sec < 0:
        return "--:--:--"
    sec = int(sec)
    return "%02d:%02d:%02d" % (sec // 3600, (sec % 3600) // 60, sec % 60)


def fetch_one(v, force=False):
    """抓取单个视频的全部文字材料，返回 dict"""
    rp = str(pick(v, "rpId", "rp_id", "id"))
    result = {"rpId": rp, "subtitle": [], "handout": "", "ppt": [], "cuts": [], "errors": []}

    # 字幕
    try:
        d = api("/cp/courseInfo/getSubtitleFile", {"rpId": rp, "type": "vtt"})
        result["subtitle"], result["subtitle_raw"] = parse_vtt(d)
    except ApiError as e:
        result["errors"].append("字幕: %s" % e)

    # 实时讲义
    try:
        h = api("/cp/courseInfo/video/queryHandoutByInfoId", {"id": rp, "userId": TOKEN})
        result["handout"] = h if isinstance(h, str) else json.dumps(h, ensure_ascii=False)
    except ApiError as e:
        result["errors"].append("讲义: %s" % e)

    # PPT / 知识点时间点（与老师讲的内容按时间戳对齐）
    try:
        p = api("/cp/courseInfo/video/queryCourseVideoZsdList", {"rpId": rp})
        result["ppt"] = p if isinstance(p, list) else (p or [])
    except ApiError as e:
        result["errors"].append("PPT时间点: %s" % e)

    # AI 视频片段（自动切知识点）
    try:
        c = api("/cp/courseInfo/video/queryCourseVideoCutList", {"rpId": rp})
        result["cuts"] = c if isinstance(c, list) else (c or [])
    except ApiError as e:
        result["errors"].append("AI片段: %s" % e)

    return result


def build_markdown(v, r):
    idx = v.get("_idx", "")
    cname = str(v.get("_course", "未命名课程"))
    title = str(pick(v, "rpName", "name", "title", default="第 %s 次课" % idx))
    date = str(pick(v, "createTime", "beginTime", "rpTime", default=""))
    lines = [
        "# %s | %s" % (cname, title),
        "",
        "- 上课时间：%s" % (date or "未标注"),
        "- 上课教室：%s" % pick(v, "roomName", default="未标注"),
        "- 关联知识点：%s" % pick(v, "knowlegeName", "knowledgeName", default="未标注"),
        "- 视频 ID：%s / 课次 ID：%s" % (r["rpId"], pick(v, "courseSchedId", default="-")),
        "- 课程编号：%s　课序号：%s　学期：%s" % (
            v.get("_course_num", ""), v.get("_fz_id", ""), v.get("_xq_code", "")),
        "",
    ]

    ppt = r.get("ppt") or []
    if ppt:
        lines += ["## PPT / 板书出现的时间点", "", "| 时间点 | 知识点 / PPT | 画面 |", "|---|---|---|"]
        for p in ppt:
            if not isinstance(p, dict):
                continue
            t = pick(p, "zsdWaitTime", "waitTime", "startTime", default="")
            sec = ts_to_sec(t) if ":" in str(t) else (float(t) if str(t).replace(".", "", 1).isdigit() else -1)
            lines.append("| %s | %s | %s |" % (
                hms(sec) if isinstance(sec, (int, float)) and sec >= 0 else str(t),
                str(pick(p, "zsdName", "name", default="")).replace("|", "/"),
                pick(p, "zsdImgPath", "imgPath", default="")))
        lines.append("")

    cuts = r.get("cuts") or []
    if cuts:
        lines += ["## 平台自动切分的知识点片段", ""]
        for c in cuts:
            if not isinstance(c, dict):
                continue
            lines.append("- [%s ~ %s] %s — %s" % (
                pick(c, "startTimeStr", default=pick(c, "startTime", default="?")),
                pick(c, "endTimeStr", default=pick(c, "endTime", default="?")),
                pick(c, "name", default="片段"),
                str(pick(c, "description", default="")).replace("\n", " ")[:300]))
        lines.append("")

    hand = (r.get("handout") or "").strip()
    if hand and hand not in ("[]", "{}", "null"):
        lines += ["## 实时讲义 / 笔记原文", "", hand[:200000], ""]

    subs = r.get("subtitle") or []
    if subs:
        lines += ["## 课堂逐字稿（带时间戳）", ""]
        for ts, txt in subs:
            sec = ts_to_sec(ts)
            tag = hms(sec) if sec >= 0 else str(ts)
            clean = re.sub(r"\s+", " ", str(txt)).strip()
            if clean:
                lines.append("[%s] %s" % (tag, clean))
        lines.append("")
    else:
        lines += ["## 课堂逐字稿", "", "> 该视频平台未提供字幕，需走语音转写兜底。", ""]

    if r.get("errors"):
        lines += ["## 抓取提示", ""] + ["- " + e for e in r["errors"]] + [""] + ["<!-- 内部资料，仅限个人学习使用 -->", ""]
    return "\n".join(lines)


def cmd_text(args):
    videos = load_json(OUT / "videos.json", None)
    if videos is None:
        videos = cmd_videos(args)
    videos = videos[:args.limit] if args.limit else videos

    state = load_json(STATE_FILE, {"done": []})
    done = set(state.get("done", []))
    missing = []
    corpus = []
    index_rows = []

    for i, v in enumerate(videos, 1):
        v["_idx"] = i
        rp = str(pick(v, "rpId", "rp_id", "id"))
        cname = safe_name(v.get("_course", "未命名课程"))
        title = safe_name(pick(v, "rpName", "name", "title", default="video"), 60)
        base = "%03d_%s" % (i, title)
        d = OUT / "transcripts" / cname
        d.mkdir(parents=True, exist_ok=True)
        md = d / (base + ".md")

        if rp in done and md.exists() and not args.force:
            log("[%d/%d] 跳过（已完成） %s / %s" % (i, len(videos), cname, title))
            text = md.read_text(encoding="utf-8")
        else:
            log("[%d/%d] 检查字幕 %s / %s (rpId=%s)" % (i, len(videos), cname, title, rp))
            r = {"rpId": rp, "subtitle": [], "handout": "", "ppt": [], "cuts": [], "errors": []}
            try:
                sub = api("/cp/courseInfo/getSubtitleFile", {"rpId": rp, "type": "vtt"})
                r["subtitle"], r["subtitle_raw"] = parse_vtt(sub)
                if not r["subtitle"] and isinstance(sub, dict) and sub.get("error"):
                    r["errors"].append("字幕尚未生成：" + str(sub.get("error")))
            except Exception as e:
                r["errors"].append("字幕: %s" % e)
            if not r["subtitle"]:
                # 云端转写排队中，不写空文件、不记完成，下次可继续收集
                missing.append({"rpId": rp, "course": cname, "title": title,
                                "courseSchedId": pick(v, "courseSchedId")})
                log("    字幕尚未生成（云端转写排队中）")
                continue
            save_json(d / (base + ".raw.json"), r)
            text = build_markdown(v, r)
            md.write_text(text, encoding="utf-8")
            done.add(rp)
            save_json(STATE_FILE, {"done": sorted(done)})
            log("    字幕 %d 条 -> %s" % (len(r["subtitle"]), md.name))

        corpus.append("\n\n" + "=" * 90 + "\n" + text)
        index_rows.append("| %d | %s | %s | %s | %s |" % (
            i, cname, title, pick(v, "roomName", default="-"),
            "[%s](transcripts/%s/%s.md)" % ("逐字稿", cname, base)))

    save_json(OUT / "missing_subtitle.json", missing)
    (OUT / "index.md").write_text(
        "# 全部课程文字材料索引\n\n共 %d 个视频，已生成逐字稿 %d 个；另有 %d 个字幕仍在云端排队中。\n\n"
        "| # | 课程 | 课次 | 教室 | 逐字稿 |\n|---|---|---|---|---|\n%s\n\n"
        "生成时间：%s\n\n> 内部资料，仅限个人学习使用，请勿外传。\n" % (
            len(videos), len(corpus), len(missing), "\n".join(index_rows),
            time.strftime("%Y-%m-%d %H:%M:%S")), encoding="utf-8")
    (OUT / "全部课程_AI语料.md").write_text("".join(corpus), encoding="utf-8")
    log("\n完成。输出目录: %s" % OUT)
    log("  汇总索引: %s" % (OUT / "index.md"))
    log("  合并语料: %s" % (OUT / "全部课程_AI语料.md"))
    log("  无字幕清单: %s (%d 个)" % (OUT / "missing_subtitle.json", len(missing)))


# ------------------------------------------------------- 提交云端字幕转写

def cmd_submit(args):
    """为「未转写」的视频提交平台云端字幕转写任务（写操作，限速分批）。"""
    videos = load_json(OUT / "videos.json", None)
    if videos is None:
        videos = cmd_videos(args)
    videos = videos[:args.limit] if args.limit else videos
    st_file = OUT / "submit_state.json"
    state = load_json(st_file, {"submitted": []})
    known = set(state.get("submitted", []))
    newly = 0

    for i, v in enumerate(videos, 1):
        rp = str(pick(v, "rpId", "rp_id", "id"))
        cname = str(v.get("_course", ""))
        title = str(pick(v, "rpName", default=""))
        if rp in known and not args.force:
            log("[%d/%d] 已提交过，跳过 %s / %s" % (i, len(videos), cname, title))
            continue
        try:
            st = api("/cp/courseInfo/video/subtitleStatusByRpId", {"rpId": rp})
        except ApiError as e:
            log("[%d/%d] 状态查询失败: %s" % (i, len(videos), e))
            continue
        status = str(st.get("status")) if isinstance(st, dict) else "?"
        msg = str(st.get("msg")) if isinstance(st, dict) else ""
        if status == "4":
            try:
                r = api("/cp/courseInfo/video/transferSubtitleByRpId", {"rpId": rp})
                newly += 1
                log("[%d/%d] 已提交转写 %s / %s -> %s" % (i, len(videos), cname, title, str(r)[:80]))
                if newly % 10 == 0:
                    log("    已提交 %d 个，暂停 10 秒，避免压满学校转写队列" % newly)
                    time.sleep(10)
            except ApiError as e:
                log("[%d/%d] 提交失败: %s" % (i, len(videos), e))
                continue
        else:
            log("[%d/%d] 状态 %s (%s)，无需重复提交" % (i, len(videos), status, msg))
        known.add(rp)
        save_json(st_file, {"submitted": sorted(known)})

    log("\n本次新提交 %d 个转写任务，累计登记 %d 个视频。" % (newly, len(known)))
    log("云端转写需要排队，稍后运行  python hubu_export.py text  收集逐字稿。")


# ---------------------------------------------------------------- 视频下载

def download_file(url, dest):
    if not url.startswith("http"):
        url = BASE + ("" if url.startswith("/") else "/") + url
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
        "Referer": BASE + "/coursePlatform/",
        "X-Token": TOKEN,
        "Cookie": COOKIE,
    })
    with urllib.request.urlopen(req, context=CTX, timeout=180) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        while True:
            chunk = r.read(1024 * 512)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if total:
                print("\r    %.1f/%.1f MB" % (got / 1048576, total / 1048576), end="", flush=True)
    print()
    return got


def cmd_download(args):
    videos = load_json(OUT / "videos.json", None)
    if videos is None:
        videos = cmd_videos(args)
    videos = videos[:args.limit] if args.limit else videos
    VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    manifest = []
    for i, v in enumerate(videos, 1):
        rp = str(pick(v, "rpId", "rp_id", "id"))
        cname = safe_name(v.get("_course", "未命名课程"))
        title = safe_name(pick(v, "rpName", "name", "title", default="video"), 60)
        log("[%d/%d] %s / %s" % (i, len(videos), cname, title))
        try:
            r = api("/cp/courseInfo/video/getVideoDownloadUrl", {"id": rp, "userId": TOKEN})
        except ApiError as e:
            log("    下载地址获取失败:", e)
            continue
        raw = r
        if isinstance(r, str):
            try:
                raw = json.loads(r)
            except Exception:
                raw = {"url": r}
        paths = raw.get("downPath", raw) if isinstance(raw, dict) else raw
        if isinstance(paths, dict):
            urls = [(k, u) for k, u in paths.items() if isinstance(u, str) and u]
        elif isinstance(paths, list):
            urls = [(str(n), u) for n, u in enumerate(paths) if isinstance(u, str) and u]
        elif isinstance(paths, str):
            urls = [("main", paths)]
        else:
            urls = []
        if args.camera != "all":
            urls = [(k, u) for k, u in urls if args.camera in str(k)]
        if not urls:
            log("    未找到机位 [%s]，原始返回: %s" % (args.camera, str(raw)[:300]))
        for label, url in urls:
            ext = re.search(r"\.(mp4|flv|m3u8|ts|avi|mkv)(\?|$)", url, re.I)
            ext = "." + ext.group(1).lower() if ext else ".mp4"
            dest = VIDEO_DIR / cname / ("%03d_%s_%s%s" % (i, title, safe_name(label, 20), ext))
            if dest.exists() and dest.stat().st_size > 0 and not args.force:
                log("    已存在，跳过:", dest.name)
                continue
            try:
                size = download_file(url, dest)
                log("    下载完成: %s (%.1f MB)" % (dest, size / 1048576))
            except Exception as e:
                log("    下载失败:", e)
        manifest.append({"rpId": rp, "course": cname, "title": title, "urls": urls})
        save_json(OUT / "download_manifest.json", manifest)
    log("\n视频存放目录: %s" % VIDEO_DIR)
    log("下载地址清单: %s" % (OUT / "download_manifest.json"))


def main():
    ap = argparse.ArgumentParser(description="课程平台批量导出工具")
    ap.add_argument("cmd", choices=["courses", "videos", "submit", "text", "download", "all"])
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 个视频")
    ap.add_argument("--camera", default="老师", help="下载机位：老师 / 学生 / 课件 / all（默认 老师）")
    ap.add_argument("--force", action="store_true", help="忽略已有结果重新抓取")
    ap.add_argument("--token", default=None, help="course_token（不推荐，会留在命令历史）")
    ap.add_argument("--append", action="store_true",
                    help="增量模式：仅把新增课次追加到清单末尾，已有序号不变")
    ap.add_argument("--dry-run", dest="dry_run", action="store_true",
                    help="配合 --append：只列出新增课次，不写入清单")
    args = ap.parse_args()
    load_token(args.token)
    if args.cmd == "courses":
        cmd_courses(args)
    elif args.cmd == "videos":
        cmd_videos(args)
    elif args.cmd == "submit":
        cmd_submit(args)
    elif args.cmd == "text":
        cmd_text(args)
    elif args.cmd == "download":
        cmd_download(args)
    elif args.cmd == "all":
        cmd_courses(args)
        cmd_videos(args)
        cmd_text(args)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("\n已中断，进度已保存，可重新运行继续。")
    except ApiError as e:
        log("接口错误:", e)
        sys.exit(1)
