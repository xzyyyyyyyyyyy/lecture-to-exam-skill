# -*- coding: utf-8 -*-
"""
并行版流水线：把「下载 + 抽 PPT」和「GPU 转写」拆成两级流水线，
并让两路 GPU 转写并发跑满显卡。

原串行版每节课：下载 25s → 抽帧 24s → 提音频 9s → 转写 90s，全程排队，
GPU 利用率只有 51%。本版：
  - P 个准备线程：下载、提音频、抽 PPT（IO + CPU），各用固定槽位 mp4，零删除、不累积
  - G 个转写线程：各持一个独立识别模型实例，消费准备好的音频（GPU）
  - 转写默认用 BatchedInferencePipeline + 词级时间戳，速度约 1.8-2 倍，
    再按词重切成 ≤12 秒细段，PPT 对齐精度不降反升
  - 断点状态与串行版共用 out/pipeline_state.json，随时可互相续跑

用法：
  python hubu_parallel.py --all
  python hubu_parallel.py --limit 2                 # 小批量验证
  python hubu_parallel.py --all --prep 2 --asr 2   # 默认并发度
  python hubu_parallel.py --all --no-batched        # 回退到串行转写（质量优先）
  python hubu_parallel.py --all --course 通信原理
  python hubu_parallel.py --all --skip-deferred    # 先跑主干课，延后课留到下一批
  python hubu_parallel.py --all --only-deferred    # 补跑延后的课程
  python hubu_parallel.py --all --no-defer         # 按清单原始顺序，不调整优先级

默认把「工程项目管理 / 工程伦理 / 习近平新时代中国特色社会主义思想概论」
排到队尾，其他课程全部跑完后自动接着跑；也可分两批手动控制。
"""
import argparse
import glob
import json
import os
import queue
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

import hubu_export as H
import hubu_pipeline as P

ROOT = Path(__file__).resolve().parent
OUT = P.OUT
AUDIO = P.AUDIO
TMP = P.TMP
NOTES = P.NOTES
TRANS = P.TRANS
SLIDES = P.SLIDES
STATE = P.STATE
FAIL_FILE = OUT / "pipeline_failed.json"
EMPTY_FILE = OUT / "empty_lectures.json"   # 三个机位都静音的空录制课
SILENT_RMS = 0.003                        # 正常课 RMS 0.05-0.09，静音课 <0.001

# 默认排到队尾、最后再跑的课程（关键词包含匹配即可，支持用户写简称）
DEFER_COURSES = ("工程项目管理", "工程伦理", "习近平新时代中国特色社会主义")

LOCK = threading.Lock()
DONE = set()
FAILED = []
STAT = {"prepared": 0, "transcribed": 0, "skipped": 0}
_tls = threading.local()


def log(*a):
    tag = getattr(_tls, "tag", "main")
    with LOCK:
        print("[%s] %s" % (tag, " ".join(str(x) for x in a)), flush=True)


def mark_done(rp):
    with LOCK:
        DONE.add(rp)
        H.save_json(STATE, {"done": sorted(DONE)})


def mark_failed(rec):
    with LOCK:
        FAILED.append(rec)
        H.save_json(FAIL_FILE, FAILED)


def job_info(i, v):
    cname = H.safe_name(v.get("_course", "未命名课程"))
    title = H.safe_name(H.pick(v, "rpName", default="video"), 60)
    base = "%03d_%s" % (i, title)
    rp = str(H.pick(v, "rpId", "rp_id", "id"))
    return {"i": i, "v": v, "cname": cname, "title": title, "base": base, "rp": rp,
            "mp3": AUDIO / cname / (base + ".mp3"),
            "jf": TRANS / cname / (base + ".json"),
            "srt": TRANS / cname / (base + ".srt"),
            "note": NOTES / cname / (base + ".md"),
            "tl": SLIDES / cname / base / "timeline.json",
            "sdir": SLIDES / cname / base}


# ------------------------------------------------------- 静音检测与自动换源

def rms_of(mp3, seconds=0):
    """解码音频算 RMS。正常课 0.05~0.09，静音轨 <0.001。"""
    cmd = [P.FFMPEG, "-v", "error", "-i", str(mp3)]
    if seconds:
        cmd += ["-t", str(seconds)]
    cmd += ["-vn", "-ac", "1", "-ar", "16000",
            "-f", "f32le", "-acodec", "pcm_f32le", "-"]
    raw = subprocess.check_output(cmd)
    a = np.frombuffer(raw, dtype="<f4")
    return float(np.sqrt(np.mean(a ** 2))) if a.size else 0.0


def probe_head_audio(url, dest):
    """只流式取前 80MB，判断备用机位开头有没有声音，避免为静音课白下 721MB。"""
    p = urllib.parse.urlsplit(url)
    u = urllib.parse.urlunsplit((p.scheme, p.netloc,
                                 urllib.parse.quote(urllib.parse.unquote(p.path), safe="/"),
                                 p.query, p.fragment))
    req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0",
                                             "Cookie": H.COOKIE})
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with urllib.request.urlopen(req, context=ctx, timeout=90) as r:
        buf = r.read(80 * 1024 * 1024)
        r.close()
    dest.write_bytes(buf)  # 覆盖写，不删除
    raw = subprocess.check_output([
        P.FFMPEG, "-v", "error", "-err_detect", "ignore_err", "-i", str(dest),
        "-t", "120", "-vn", "-ac", "1", "-ar", "16000",
        "-f", "f32le", "-acodec", "pcm_f32le", "-"], stderr=subprocess.DEVNULL)
    a = np.frombuffer(raw, dtype="<f4")
    return (float(np.sqrt(np.mean(a ** 2))) if a.size else 0.0), len(buf)


def replace_audio(mp4, mp3):
    """从备用机位 mp4 覆盖生成音频（覆盖写，不删除任何文件）。"""
    mp3.parent.mkdir(parents=True, exist_ok=True)
    subprocess.check_call([
        P.FFMPEG, "-y", "-v", "error", "-i", str(mp4),
        "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(mp3)])


def record_empty(job, checked):
    with LOCK:
        recs = H.load_json(EMPTY_FILE, []) or []
        rec = {"index": job["i"], "course": job["cname"], "base": job["base"],
               "rpId": job["rp"], "reason": "所有机位音轨均为静音，疑似空录制",
               "checked": checked, "slides": len(job["slides"] or [])}
        recs = [r for r in recs if r.get("rpId") != job["rp"]] + [rec]
        H.save_json(EMPTY_FILE, recs)
    log("  判定为空录制 -> 已记入 %s" % EMPTY_FILE.name)


def ensure_audio(job, urls, wid, args):
    """课件机位静音时，先廉价预检备用机位，只有确认有声才完整下载换源。"""
    rms = rms_of(job["mp3"])
    job["silent"] = False
    if rms >= SILENT_RMS:
        return rms
    log("  ⚠ 课件机位音轨静音 (全片 RMS %.5f)，探测备用机位" % rms)
    checked = []
    for cand in args.fallback_cameras.split(","):
        cand = cand.strip()
        b_key = next((k for k in urls if cand in k), None)
        if not b_key:
            continue
        try:
            probe = TMP / ("_par%d_probe.mp4" % wid)
            head_rms, got = probe_head_audio(urls[b_key], probe)
            checked.append({"camera": cand, "head_rms": round(head_rms, 5),
                            "probe_mb": round(got / 1048576, 1)})
            log("  %s 机位前 2 分钟 RMS %.5f（仅取 %.0fMB 预检）" %
                (cand, head_rms, got / 1048576))
            if head_rms < SILENT_RMS:
                continue
            mp4b = TMP / ("_par%d_audio.mp4" % wid)
            P.download_camera(urls[b_key], mp4b, job["rp"] + "_" + b_key)
            replace_audio(mp4b, job["mp3"])
            new_rms = rms_of(job["mp3"])
            log("  已换用 %s 机位音源，RMS %.5f" % (cand, new_rms))
            if new_rms >= SILENT_RMS:
                job["a_key"] = b_key
                return new_rms
        except Exception as e:
            log("  %s 机位预检失败: %s" % (cand, str(e)[:150]))
    job["silent"] = True
    record_empty(job, checked)
    return rms


# ------------------------------------------------------------------ 准备阶段

def prepare_one(job, wid, args):
    """下载 + 提音频 + 抽 PPT。每个 worker 固定一个槽位文件，靠覆盖写复用。"""
    rp, cname, base = job["rp"], job["cname"], job["base"]
    urls = P.get_camera_urls(rp)
    a_key = next((k for k in urls if args.audio_camera in k), None)
    p_key = next((k for k in urls if "课件" in k), None)
    if not a_key or not p_key:
        raise RuntimeError("缺少所需机位，可用: %s" % list(urls))
    job["a_key"] = a_key

    # 49 分钟 48kbps 音频约 17MB；不足 1MB 视为上次中断留下的半截文件
    need_audio = not (job["mp3"].exists() and job["mp3"].stat().st_size > 1024 * 1024)
    # 进程被中断时 timeline.json 可能只写了一半，需校验 JSON 而不是只看文件存在
    need_slides = True
    if job["tl"].exists():
        try:
            json.loads(job["tl"].read_text(encoding="utf-8"))
            need_slides = False
        except Exception:
            job["tl"].write_text("", encoding="utf-8")  # 覆盖为空，触发重新抽帧，不删文件
    job["slides"] = None

    if need_audio or need_slides:
        mp4 = TMP / ("_par%d.mp4" % wid)
        P.download_camera(urls[a_key], mp4, rp + "_" + a_key)
        if need_audio:
            # 半截文件先覆盖为 0 字节，extract_audio 才会重新生成（不删除任何文件）
            if job["mp3"].exists() and job["mp3"].stat().st_size <= 1024 * 1024:
                job["mp3"].write_bytes(b"")
            P.extract_audio(mp4, job["mp3"])
        if need_slides:
            job["slides"] = P.extract_slides(mp4, job["sdir"], job["tl"],
                                             args.slide_step, args.slide_threshold)
        if args.keep_video:
            P.keep_copy(mp4, cname, base, a_key)
    if not need_slides:
        job["slides"] = json.loads(job["tl"].read_text(encoding="utf-8"))
    if job["slides"] is None:
        job["slides"] = []

    ensure_audio(job, urls, wid, args)

    with LOCK:
        STAT["prepared"] += 1
    log("准备完成 %s / %s (音频%s PPT %d页)" % (
        cname, base, "新提取" if need_audio else "复用", len(job["slides"])))
    return job


def prepare_worker(todo, ready, args, wid):
    _tls.tag = "P%d" % wid
    while True:
        job = todo.get()
        if job is None:
            todo.task_done()
            return
        try:
            ready.put(prepare_one(job, wid, args))
        except KeyboardInterrupt:
            todo.task_done()
            return
        except Exception as e:
            log("准备失败 %s / %s : %s" % (job["cname"], job["base"], str(e)[:220]))
            mark_failed({"rpId": job["rp"], "course": job["cname"], "title": job["base"],
                         "stage": "prepare", "error": str(e)[:300]})
        finally:
            todo.task_done()


# ------------------------------------------------------------------ 转写阶段

def build_model(args):
    """每个转写线程持有独立模型实例，避免跨线程共享 CTranslate2 模型。"""
    from faster_whisper import WhisperModel, BatchedInferencePipeline
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    if args.device != "cpu":
        try:
            m = WhisperModel(args.model, device="cuda", compute_type="float16")
            list(m.transcribe(np.zeros(16000, dtype=np.float32), language="zh",
                              beam_size=1, vad_filter=False)[0])
            pipe = BatchedInferencePipeline(model=m) if args.batched else None
            log("模型 %s / GPU，%s" % (args.model, "批量推理" if pipe else "串行推理"))
            return m, pipe
        except Exception as e:
            log("GPU 不可用，回退 CPU: %s" % str(e)[:150])
    m = WhisperModel(args.model, device="cpu", compute_type="int8", cpu_threads=8)
    return m, None


def segments_from_words(segs, max_span=12.0):
    """用词级时间戳把长段切成 ≤max_span 秒的细段，保证 PPT 时间轴对齐精度。"""
    out = []
    for s in segs:
        ws = list(getattr(s, "words", None) or [])
        if not ws:
            txt = (s.text or "").strip()
            if txt:
                out.append({"start": round(float(s.start), 2),
                            "end": round(float(s.end), 2), "text": txt})
            continue
        cur, st, en = [], None, None
        for w in ws:
            a, b = float(w.start), float(w.end)
            if st is None:
                st = a
            cur.append(str(w.word))
            en = b
            if en - st >= max_span:
                out.append({"start": round(st, 2), "end": round(en, 2),
                            "text": "".join(cur).strip()})
                cur, st = [], None
        if cur and st is not None:
            out.append({"start": round(st, 2), "end": round(en, 2),
                        "text": "".join(cur).strip()})
    return [x for x in out if x["text"]]


def do_transcribe(job, model, pipe, args):
    cname, base = job["cname"], job["base"]
    if job.get("silent"):
        # 三个机位都静音：不生成假的空逐字稿，改写成一份说明，并记入断点避免反复探测
        job["jf"].parent.mkdir(parents=True, exist_ok=True)
        job["jf"].write_text("[]", encoding="utf-8")
        job["srt"].write_text("", encoding="utf-8")
        n = len(job["slides"] or [])
        text = ("# %s / %s\n\n> ⚠ **本节没有可用声音，未生成逐字稿。**\n>\n"
                "> 自动检测：课件机位全片音轨静音；又流式预检了老师、学生机位，"
                "开头同样无有效声音，判定为空录制（停课 / 录播未拾音）。\n>\n"
                "> 课件画面共 %d 页。若你确认这节课实际上过课，可手动复核其他音源。\n" % (
                    cname, base, n))
        job["note"].parent.mkdir(parents=True, exist_ok=True)
        job["note"].write_text(text, encoding="utf-8")
        mark_done(job["rp"])
        with LOCK:
            STAT["transcribed"] += 1
        log("空录制，已写说明笔记: %s" % base)
        return
    # 复用前必须校验 JSON 完整（进程被中断时可能只写了一半），否则重新转写
    segs = None
    if job["jf"].exists() and job["srt"].exists() and not args.force_asr:
        try:
            _s = json.loads(job["jf"].read_text(encoding="utf-8"))
            if isinstance(_s, list) and _s:
                segs = _s
        except Exception:
            pass
    if segs is not None:
        log("转写已存在，复用 %d 段: %s" % (len(segs), base))
        job["srt"].write_text("\n".join(
            "%d\n%s --> %s\n%s\n" % (n, P.srt_time(s["start"]), P.srt_time(s["end"]), s["text"])
            for n, s in enumerate(segs, 1)), encoding="utf-8")
    else:
        audio = P.decode_audio(job["mp3"])
        prompt = "以下是一段《%s》大学课堂录音。%s" % (cname, P.hotwords_for(cname))
        t0 = time.time()
        if pipe is not None:
            it, _ = pipe.transcribe(
                audio, language="zh", batch_size=args.batch_size, beam_size=5,
                vad_filter=True, condition_on_previous_text=False,
                without_timestamps=False, word_timestamps=True, initial_prompt=prompt)
            segs = segments_from_words(list(it))
        else:
            it, _ = model.transcribe(
                audio, language="zh", beam_size=5, vad_filter=True,
                condition_on_previous_text=False, initial_prompt=prompt)
            segs = [{"start": round(s.start, 2), "end": round(s.end, 2),
                     "text": s.text.strip()} for s in it if s.text.strip()]
        dt = time.time() - t0
        job["jf"].parent.mkdir(parents=True, exist_ok=True)
        job["jf"].write_text(json.dumps(segs, ensure_ascii=False, indent=1), encoding="utf-8")
        job["srt"].write_text("\n".join(
            "%d\n%s --> %s\n%s\n" % (n, P.srt_time(s["start"]), P.srt_time(s["end"]), s["text"])
            for n, s in enumerate(segs, 1)), encoding="utf-8")
        chars = sum(len(s["text"]) for s in segs)
        log("转写完成 %s: %d 段 / %d 字 / %.1fs (%.0f×实时)" % (
            base, len(segs), chars, dt, (len(audio) / 16000) / max(dt, 0.1)))

    P.build_note(job["v"], segs, job["slides"], job["a_key"], job["note"],
                 "../../slides/%s/%s" % (cname, base))
    mark_done(job["rp"])
    with LOCK:
        STAT["transcribed"] += 1
    log("完成 %s / %s -> 累计 %d" % (cname, base, STAT["transcribed"]))


def asr_worker(ready, args, wid):
    _tls.tag = "G%d" % wid
    model, pipe = build_model(args)
    while True:
        job = ready.get()
        if job is None:
            ready.task_done()
            return
        try:
            do_transcribe(job, model, pipe, args)
        except KeyboardInterrupt:
            ready.task_done()
            return
        except Exception as e:
            log("转写失败 %s / %s : %s" % (job["cname"], job["base"], str(e)[:220]))
            mark_failed({"rpId": job["rp"], "course": job["cname"], "title": job["base"],
                         "stage": "transcribe", "error": str(e)[:300]})
        finally:
            ready.task_done()


# ------------------------------------------------------------------ 汇总

def rebuild_index(videos):
    rows, corpus = [], []
    for i, v in enumerate(videos, 1):
        j = job_info(i, v)
        if j["note"].exists():
            rows.append("| %d | %s | %s | [笔记](notes/%s/%s.md) |" %
                        (i, j["cname"], j["title"], j["cname"], j["base"]))
            corpus.append(j["note"].read_text(encoding="utf-8"))
    (OUT / "index.md").write_text(
        "# 课程笔记索引（声音 + PPT + 逐字稿）\n\n已完成 %d / %d 个视频，失败 %d 个。\n\n"
        "| # | 课程 | 课次 | 笔记 |\n|---|---|---|---|\n%s\n\n生成时间：%s\n\n"
        "> 内部资料，仅限个人学习使用，请勿外传。\n" % (
            len(rows), len(videos), len(FAILED), "\n".join(rows),
            time.strftime("%Y-%m-%d %H:%M:%S")), encoding="utf-8")
    # 每节之间必须有独立分隔线，否则 AI 分节时首节标题会与分隔线粘连、后续节无边界
    (OUT / "全部课程_AI语料.md").write_text(
        ("\n\n" + "=" * 90 + "\n\n").join(corpus), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="并行版课程录播转文字流水线")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--course", default="")
    ap.add_argument("--rp", default="",
                    help="只处理指定课次 rpId（逗号分隔，支持前缀匹配），用于增量补跑")
    ap.add_argument("--model", default="small")
    ap.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"])
    ap.add_argument("--audio-camera", default="课件")
    ap.add_argument("--fallback-cameras", default="老师,学生",
                    help="课件机位静音时依次预检的备用音源（逗号分隔）")
    ap.add_argument("--prep", type=int, default=2, help="准备线程数（下载+抽帧）")
    ap.add_argument("--asr", type=int, default=2, help="GPU 转写线程数")
    ap.add_argument("--batch-size", type=int, default=8, help="批量推理 batch size")
    ap.add_argument("--no-batched", dest="batched", action="store_false",
                    help="回退到串行 transcribe（质量优先、速度较慢）")
    ap.add_argument("--force-asr", action="store_true", help="忽略已有逐字稿重新转写")
    ap.add_argument("--force", action="store_true", help="忽略断点，全部重跑")
    ap.add_argument("--keep-video", action="store_true")
    ap.add_argument("--slide-step", type=int, default=5)
    ap.add_argument("--slide-threshold", type=float, default=6.0)
    ap.add_argument("--defer", default=",".join(DEFER_COURSES),
                    help="排到队尾最后再跑的课程关键词，逗号分隔")
    ap.add_argument("--no-defer", action="store_true", help="不延后任何课程，按清单原始顺序")
    ap.add_argument("--skip-deferred", action="store_true",
                    help="只跑非延后课程，跑完即停（延后课程留到下次手动跑）")
    ap.add_argument("--only-deferred", action="store_true",
                    help="只跑延后课程（配合 --skip-deferred 分两批）")
    ap.set_defaults(batched=True)
    args = ap.parse_args()

    H.load_token()
    P.setup_cuda_dlls()
    videos = H.load_json(OUT / "videos.json", None)
    if videos is None:
        print("请先运行: python hubu_export.py videos")
        sys.exit(2)
    # 始终保留全量清单里的原始序号，保证文件名/断点在筛选后仍一致
    all_videos = videos
    indexed = [(i, v) for i, v in enumerate(all_videos, 1)]
    if args.course:
        indexed = [(i, v) for i, v in indexed
                   if args.course in str(v.get("_course", ""))]
    if args.rp:
        _ids = [x.strip() for x in args.rp.split(",") if x.strip()]
        indexed = [(i, v) for i, v in indexed
                   if any(str(H.pick(v, "rpId", "rp_id", "id")).startswith(x) for x in _ids)]
    if not args.all and args.limit:
        indexed = indexed[:args.limit]

    global DONE, FAILED
    DONE = set() if args.force else set(H.load_json(STATE, {"done": []}).get("done", []))
    FAILED = H.load_json(FAIL_FILE, []) or []
    TMP.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)

    todo = queue.Queue()
    ready = queue.Queue(maxsize=max(4, args.asr * 2))
    kws = [] if args.no_defer else [k.strip() for k in args.defer.split(",") if k.strip()]
    pending = []
    for i, v in indexed:
        j = job_info(i, v)
        j["deferred"] = any(k in j["cname"] for k in kws)
        # 空录制的说明笔记很短（<500 字节），不能按字数判为「没做完」而反复重跑
        note_ok = False
        if j["note"].exists():
            try:
                _txt = j["note"].read_text(encoding="utf-8")
                note_ok = ("没有可用声音" in _txt) or len(_txt) > 500
            except Exception:
                note_ok = False
        if (j["rp"] in DONE and note_ok
                and not args.force and not args.force_asr):
            STAT["skipped"] += 1
            continue
        pending.append(j)

    if args.skip_deferred:
        pending = [j for j in pending if not j["deferred"]]
    elif args.only_deferred:
        pending = [j for j in pending if j["deferred"]]
    elif kws:
        pending.sort(key=lambda j: 1 if j["deferred"] else 0)  # 稳定排序，保留课内原顺序

    n_def = sum(1 for j in pending if j["deferred"])
    log("待处理 %d 个，已完成跳过 %d 个 | 准备线程 %d / 转写线程 %d / %s" % (
        len(pending), STAT["skipped"], args.prep, args.asr,
        "批量推理" if args.batched else "串行推理"))
    if kws and not (args.skip_deferred or args.only_deferred):
        log("队列顺序：先跑 %d 节其他课程，最后跑 %d 节延后课程 [%s]" % (
            len(pending) - n_def, n_def, " / ".join(kws)))
    elif args.skip_deferred:
        log("本批只跑非延后课程 %d 节，结束后不碰延后课程" % len(pending))
    elif args.only_deferred:
        log("本批只跑延后课程 %d 节" % len(pending))

    pw = [threading.Thread(target=prepare_worker, args=(todo, ready, args, w),
                           daemon=True) for w in range(args.prep)]
    gw = [threading.Thread(target=asr_worker, args=(ready, args, w),
                           daemon=True) for w in range(args.asr)]
    for t in pw + gw:
        t.start()
    for j in pending:
        todo.put(j)
    for _ in pw:
        todo.put(None)
    todo.join()
    for t in pw:
        t.join()
    for _ in gw:
        ready.put(None)
    for t in gw:
        t.join()

    H.save_json(FAIL_FILE, FAILED)
    rebuild_index(all_videos)
    log("\n全部结束：本次完成 %d，跳过 %d，失败 %d" %
        (STAT["transcribed"], STAT["skipped"], len(FAILED)))
    log("索引 -> %s" % (OUT / "index.md"))
    log("语料 -> %s" % (OUT / "全部课程_AI语料.md"))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("\n已中断，进度已保存，重跑自动续传。")
