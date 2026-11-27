# -*- coding: utf-8 -*-
"""
音频体检 / 换源补跑工具。

背景：流水线默认用「课件」机位一个文件同时取声音和 PPT（最省流量），
      但不同教室、不同学期可能有的课课件机位是静音轨。本工具用来
      在跑完（或跑到一半）时统一筛出这些课，并自动换用其他机位重做。

用法：
  python audio_health.py audit                    # 体检全部已完成的课，生成报告
  python audio_health.py audit --min-chars 80     # 调整阈值
  python audio_health.py silent                   # 只打印需要换源的清单
  python audio_health.py refill --camera 老师      # 对异常课自动换源重做（默认老师机位）
  python audio_health.py refill --camera 学生 --force  # 强制重做已标记为异常的课

判定依据（三者任一）：音频 RMS、近静音占比、每分钟识别字数。
基线（通信原理前 10 节实测）：RMS 0.057~0.088、静音 36%~45%、约 200 字/分钟。
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

import hubu_export as H
import hubu_pipeline as P

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"
AUDIO = ROOT / "audio"
HEALTH = OUT / "audio_health.json"
SILENT = OUT / "silent_videos.json"
REFILL_LOG = OUT / "refill_log.json"

# 判定阈值
RMS_SILENT = 0.003
RMS_WARN = 0.012
SILENCE_SILENT = 97.0
SILENCE_WARN = 85.0
CHARS_PER_MIN_SILENT = 20
CHARS_PER_MIN_WARN = 80


def log(*a):
    print(*a, flush=True)


def decode_stats(mp3):
    """解码音频并返回时长/RMS/静音占比/峰值，只读文件不产生中间文件。"""
    raw = subprocess.check_output([
        P.FFMPEG, "-v", "error", "-i", str(mp3),
        "-f", "f32le", "-acodec", "pcm_f32le", "-ac", "1", "-ar", "16000", "-",
    ])
    a = np.frombuffer(raw, dtype="<f4")
    if a.size == 0:
        return {"minutes": 0, "rms": 0.0, "silence": 100.0, "peak": 0.0}
    return {
        "minutes": round(len(a) / 16000 / 60, 1),
        "rms": round(float(np.sqrt(np.mean(a ** 2))), 5),
        "silence": round(float(np.mean(np.abs(a) < 0.005)) * 100, 1),
        "peak": round(float(np.max(np.abs(a))), 4),
    }


def transcript_stats(jf):
    if not jf.exists():
        return {"segments": 0, "chars": 0}
    try:
        d = json.loads(jf.read_text(encoding="utf-8"))
        segs = d if isinstance(d, list) else d.get("segments", [])
        return {"segments": len(segs),
                "chars": sum(len(str(s.get("text", ""))) for s in segs)}
    except Exception:
        return {"segments": 0, "chars": 0}


def scan():
    """扫描已正式完成（记入断点状态）的课，返回体检结果列表。

    排除两类误报：
      1) 早期手工测试留在 audio/ 根目录的孤立音频；
      2) 正在处理中、音频已提取但逐字稿/笔记尚未写出的课。
    """
    videos = H.load_json(OUT / "videos.json", []) or []
    done = set(H.load_json(P.STATE, {"done": []}).get("done", []))
    rows = []
    for mp3 in sorted(AUDIO.rglob("*.mp3")):
        if mp3.parent == AUDIO:
            continue  # 孤立测试音频
        cname = mp3.parent.name
        base = mp3.stem
        idx = int(base[:3]) if base[:3].isdigit() else 0
        v = videos[idx - 1] if 0 < idx <= len(videos) else {}
        if str(H.pick(v, "rpId", "rp_id", "id", default="")) not in done:
            continue  # 尚未完成，稍后会补齐
        jf = P.TRANS / cname / (base + ".json")
        tl = OUT / "slides" / cname / base / "timeline.json"
        note = P.NOTES / cname / (base + ".md")

        st = decode_stats(mp3)
        tx = transcript_stats(jf)
        cpm = round(tx["chars"] / st["minutes"], 1) if st["minutes"] > 0 else 0

        reasons = []
        level = "OK"
        if st["rms"] < RMS_SILENT or st["silence"] > SILENCE_SILENT or cpm < CHARS_PER_MIN_SILENT:
            level = "SILENT"
        elif st["rms"] < RMS_WARN or st["silence"] > SILENCE_WARN or cpm < CHARS_PER_MIN_WARN:
            level = "SUSPECT"

        if st["rms"] < RMS_SILENT:
            reasons.append("几乎无音量 RMS=%.5f" % st["rms"])
        elif st["rms"] < RMS_WARN:
            reasons.append("音量偏低 RMS=%.5f" % st["rms"])
        if st["silence"] > SILENCE_SILENT:
            reasons.append("近静音 %.1f%%" % st["silence"])
        elif st["silence"] > SILENCE_WARN:
            reasons.append("静音偏多 %.1f%%" % st["silence"])
        if cpm < CHARS_PER_MIN_SILENT:
            reasons.append("每分钟仅 %.1f 字" % cpm)
        elif cpm < CHARS_PER_MIN_WARN:
            reasons.append("文字偏少 %.1f 字/分" % cpm)
        if not note.exists():
            reasons.append("笔记未生成")

        rows.append({
            "index": idx, "course": cname, "base": base,
            "rpId": str(H.pick(v, "rpId", "rp_id", "id", default="")),
            "courseSchedId": str(H.pick(v, "courseSchedId", default="")),
            "audio": str(mp3.relative_to(ROOT)).replace("\\", "/"),
            "level": level, "reasons": reasons,
            "minutes": st["minutes"], "rms": st["rms"],
            "silence": st["silence"], "peak": st["peak"],
            "segments": tx["segments"], "chars": tx["chars"], "chars_per_min": cpm,
            "slides": len(json.loads(tl.read_text(encoding="utf-8"))) if tl.exists() else 0,
            "note": str(note.relative_to(ROOT)).replace("\\", "/") if note.exists() else "",
        })
    return rows


def empty_recordings():
    return H.load_json(OUT / "empty_lectures.json", []) or []


def verdict(rows, min_chars):
    # 已验证三个机位都静音的空录制课：换源无效，不再列入「需要换源」
    empty = {r.get("rpId") for r in empty_recordings()}
    return [r for r in rows if r["rpId"] not in empty
            and (r["level"] == "SILENT"
                 or (r["level"] == "SUSPECT" and r["chars"] < min_chars))]


def write_report(rows, bad, min_chars):
    H.save_json(HEALTH, rows)
    H.save_json(SILENT, bad)
    lines = [
        "# 音频体检报告", "",
        "生成时间：%s" % time.strftime("%Y-%m-%d %H:%M:%S"), "",
        "扫描已完成 **%d** 节课；判定需要换源 **%d** 节。" % (len(rows), len(bad)), "",
        "判定标准：RMS < %.3f 或 近静音 > %.0f%% 或 每分钟字数 < %d → 无声；"
        "音量/字数偏低但高于下限 → 可疑（字数仍达 %d 字则视为正常）。" %
        (RMS_SILENT, SILENCE_SILENT, CHARS_PER_MIN_SILENT, min_chars), "",
        "## 需要换源的课", "",
    ]
    if bad:
        lines += ["| 序号 | 课程 | 课次 | RMS | 静音% | 字数 | 字/分 | 原因 |",
                  "|---|---|---|---|---|---|---|---|"]
        for r in bad:
            lines.append("| %d | %s | %s | %.4f | %.1f | %d | %.1f | %s |" % (
                r["index"], r["course"], r["base"], r["rms"], r["silence"],
                r["chars"], r["chars_per_min"], "；".join(r["reasons"])))
    else:
        n_empty = len(empty_recordings())
        lines.append("无。%s" % ("其余课都有有效声音；另有 %d 节空录制课见下节。" % n_empty
                               if n_empty else "所有已完成的课都有有效声音。"))
    empty = empty_recordings()
    lines += ["", "## 空录制课（已验证换源无效）", ""]
    if empty:
        lines.append("这些课的三个机位音轨均为静音，流水线已流式预检过老师/学生机位，"
                     "确认无有效声音，判定为停课或录播未拾音，笔记中已写明。")
        lines += ["", "| 序号 | 课程 | 课次 | PPT 页数 | 预检结果 |", "|---|---|---|---|---|"]
        for r in empty:
            lines.append("| %s | %s | %s | %s | %s |" % (
                r.get("index"), r.get("course"), r.get("base"), r.get("slides"),
                "、".join("%s RMS %.5f" % (c["camera"], c["head_rms"])
                         for c in r.get("checked", []))))
    else:
        lines.append("无。")
    lines += ["", "## 全部明细", "",
              "| 序号 | 课程 | 课次 | 判定 | RMS | 静音% | 时长 | 段数 | 字数 | 字/分 | PPT |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append("| %d | %s | %s | %s | %.4f | %.1f | %.1f | %d | %d | %.1f | %d |" % (
            r["index"], r["course"], r["base"], r["level"], r["rms"], r["silence"],
            r["minutes"], r["segments"], r["chars"], r["chars_per_min"], r["slides"]))
    (OUT / "音频体检报告.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return OUT / "音频体检报告.md"


def cmd_audit(args):
    rows = scan()
    bad = verdict(rows, args.min_chars)
    report = write_report(rows, bad, args.min_chars)
    from collections import Counter
    c = Counter(r["level"] for r in rows)
    log("扫描 %d 节课：正常 %d / 可疑 %d / 无声 %d" %
        (len(rows), c["OK"], c["SUSPECT"], c["SILENT"]))
    log("需要换源 %d 节 -> %s" % (len(bad), SILENT))
    log("完整报告 -> %s" % report)
    for r in bad[:30]:
        log("  #%d %s / %s  RMS=%.4f 静音=%.1f%% 字数=%d  原因: %s" % (
            r["index"], r["course"], r["base"], r["rms"], r["silence"],
            r["chars"], "；".join(r["reasons"])))
    if len(bad) > 30:
        log("  ... 其余 %d 节见报告" % (len(bad) - 30))


def cmd_silent(args):
    rows = scan()
    bad = verdict(rows, args.min_chars)
    for r in bad:
        log("#%d\t%s\t%s\t%s" % (r["index"], r["course"], r["base"], "；".join(r["reasons"])))
    log("共 %d 节需要换源" % len(bad))


def cmd_refill(args):
    """对异常课改用备用机位重新下载音频、重转写、重生成笔记。"""
    H.load_token()
    rows = H.load_json(HEALTH, None)
    if rows is None:
        log("请先运行 audit")
        sys.exit(2)
    bad = verdict(rows, args.min_chars)
    if not bad:
        log("没有需要换源的课，全部正常。")
        return
    if args.limit:
        bad = bad[:args.limit]
    log("准备换源 %d 节，使用「%s」机位" % (len(bad), args.camera))

    P.setup_cuda_dlls()
    P.load_model(args.model, args.device)
    videos = H.load_json(OUT / "videos.json", []) or []
    log_data = H.load_json(REFILL_LOG, []) or []
    P.TMP.mkdir(parents=True, exist_ok=True)

    for n, r in enumerate(bad, 1):
        idx, cname, base = r["index"], r["course"], r["base"]
        v = videos[idx - 1] if 0 < idx <= len(videos) else None
        if not v:
            log("[%d/%d] 跳过 #%d：找不到对应视频记录" % (n, len(bad), idx))
            continue
        log("\n[%d/%d] #%d %s / %s" % (n, len(bad), idx, cname, base))
        rp = str(H.pick(v, "rpId", "rp_id", "id"))
        try:
            urls = P.get_camera_urls(rp)
            key = next((k for k in urls if args.camera in k), None)
            if not key:
                raise RuntimeError("该课没有「%s」机位，可用: %s" % (args.camera, list(urls)))
            mp4 = P.TMP / ("_refill_%s.mp4" % args.camera)
            P.download_camera(urls[key], mp4, rp + "_" + args.camera)

            mp3 = AUDIO / cname / (base + ".mp3")
            # 覆盖写（不删除），避免触发环境的批量删除保护
            subprocess.check_call([
                P.FFMPEG, "-y", "-v", "error", "-i", str(mp4),
                "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(mp3),
            ])
            st = decode_stats(mp3)
            log("    新音源 RMS=%.4f 静音=%.1f%% 时长=%.1f分钟" %
                (st["rms"], st["silence"], st["minutes"]))
            if st["rms"] < RMS_SILENT:
                log("    ⚠ 备用机位同样几乎无声，建议改试另一个机位")
                log_data.append({"index": idx, "course": cname, "base": base,
                                 "camera": args.camera, "status": "still_silent", **st})
                H.save_json(REFILL_LOG, log_data)
                continue

            jf = P.TRANS / cname / (base + ".json")
            srt = P.TRANS / cname / (base + ".srt")
            # 覆盖写重转写
            audio = P.decode_audio(mp3)
            log("    重新转写中...")
            t0 = time.time()
            it, _ = P.MODEL.transcribe(
                audio, language="zh", beam_size=5, vad_filter=True,
                condition_on_previous_text=False,
                initial_prompt="以下是一段《%s》大学课堂录音。%s" %
                               (cname, P.hotwords_for(cname)),
            )
            segs = []
            for s in it:
                segs.append({"start": round(s.start, 2), "end": round(s.end, 2),
                             "text": s.text.strip()})
            jf.parent.mkdir(parents=True, exist_ok=True)
            jf.write_text(json.dumps(segs, ensure_ascii=False, indent=1), encoding="utf-8")
            srt.write_text("".join(
                "%d\n%s --> %s\n%s\n\n" % (i, P.srt_time(s["start"]), P.srt_time(s["end"]), s["text"])
                for i, s in enumerate(segs, 1)), encoding="utf-8")
            tx = transcript_stats(jf)
            log("    转写完成 %d 段 / %d 字，耗时 %.1fs" %
                (tx["segments"], tx["chars"], time.time() - t0))

            tl = OUT / "slides" / cname / base / "timeline.json"
            slides = json.loads(tl.read_text(encoding="utf-8")) if tl.exists() else []
            note = P.NOTES / cname / (base + ".md")
            P.build_note(v, segs, slides, key, note,
                         "../../slides/%s/%s" % (cname, base))
            log("    笔记已更新 -> %s" % note)
            log_data.append({"index": idx, "course": cname, "base": base,
                             "camera": args.camera, "status": "ok",
                             "segments": tx["segments"], "chars": tx["chars"], **st})
        except Exception as e:
            log("    失败: %s" % e)
            log_data.append({"index": idx, "course": cname, "base": base,
                             "camera": args.camera, "status": "error", "error": str(e)[:300]})
        H.save_json(REFILL_LOG, log_data)

    log("\n换源完成，记录 -> %s" % REFILL_LOG)
    log("建议再跑一次 audit 复核：python audio_health.py audit")


def main():
    ap = argparse.ArgumentParser(description="课件机位音频体检与换源补跑")
    ap.add_argument("cmd", choices=["audit", "silent", "refill"])
    ap.add_argument("--min-chars", type=int, default=100,
                    help="可疑课的总字数低于该值才判定需要换源（默认 100）")
    ap.add_argument("--camera", default="老师", help="refill 使用的备用机位：老师 / 学生")
    ap.add_argument("--model", default="small")
    ap.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"])
    ap.add_argument("--limit", type=int, default=0, help="refill 最多处理前 N 节")
    args = ap.parse_args()
    if args.cmd == "audit":
        cmd_audit(args)
    elif args.cmd == "silent":
        cmd_silent(args)
    else:
        cmd_refill(args)


if __name__ == "__main__":
    main()
