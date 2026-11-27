#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
课程录播 -> 「声音 + PPT + 带时间戳逐字稿」一键流水线（全程本地离线转写）

对每个录播视频：
  1. 默认只下载「课件机位」一个 mp4（约 128MB，实测自带 48kHz 单声道音轨），
     同一个文件既抽 PPT 画面又提声音 —— 全量约 24GB，比下三个机位省 6 倍
  2. 每 5 秒抽一帧 -> 图像去重 -> 每页 PPT + 出现时间点
  3. faster-whisper 本地 GPU/CPU 转写，全程音频不上传任何外部服务
  4. 把 PPT 页面按时间轴插进逐字稿，合成一份 Markdown 笔记
  5. 临时 mp4 用固定文件名 + 标记复用，抽帧走内存管道，全程不删除任何文件
     （避免触发批量删除保护）；最终只留音频、PPT 图片和文字，190 节约 4-6 GB

机位实测（同一段课堂录音）：老师机位识别置信度最高(-0.313)、术语最准；
课件机位音量最大、内容最全；学生机位最差。所以：
  默认 --audio-camera 课件 = 最省；--audio-camera 老师 = 最准（需多下 721MB/节）

用法：
  python hubu_pipeline.py --limit 1                  # 先跑一节课验证
  python hubu_pipeline.py --course 通信原理           # 只跑某门课
  python hubu_pipeline.py --all                      # 全部 190 个视频
  python hubu_pipeline.py --all --audio-camera 老师   # 改用最清晰音源
  python hubu_pipeline.py --all --model medium        # 换更大模型（实测中文未必更好）
  python hubu_pipeline.py --all --keep-video          # 保留原始 mp4

可选： --force 重跑已完成项  --device cpu 强制 CPU  --slide-step 5 抽帧间隔秒
       --slide-threshold 6 画面变化阈值（越小页数越多）

断点续传：out/pipeline_state.json 记录每个 rpId 完成阶段，中断后重跑会接着走。
限速：每个网络请求间隔 0.25s，视频逐个下载，不给学校服务器施压。

注意：平台标注「内部资料，请勿外传」，产出仅供个人复习使用。
"""

import argparse
import glob
import json
import os
import subprocess
import sys
import time
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import hubu_export as H

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"
AUDIO = ROOT / "audio"
SLIDES = OUT / "slides"
TRANS = OUT / "transcripts"
NOTES = OUT / "notes"
STATE = OUT / "pipeline_state.json"
TMP = ROOT / "_tmp"

import imageio_ffmpeg
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()

MODEL = None
DEVICE = None

# 按课程注入简短术语提示。实测短提示明显改善专有名词，
# 而把长术语表整段塞进 initial_prompt 反而会诱发模型幻觉，务必保持精简。
SHORT_PROMPTS = {
    "通信原理": "涉及2FSK、2PSK、功率谱密度、主瓣、零点间隔、Sa函数、码间串扰、奈奎斯特准则等术语。",
    "微机原理": "涉及寄存器、中断、寻址方式、汇编指令、总线时序、存储器、堆栈、DMA等术语。",
    "微波技术": "涉及传输线、阻抗匹配、驻波比、反射系数、史密斯圆图、波导、S参数等术语。",
    "数字图像": "涉及灰度直方图、卷积滤波、傅里叶变换、边缘检测、阈值分割、采样量化等术语。",
    "锁相技术": "涉及锁相环、鉴相器、压控振荡器、环路滤波器、捕获带、相位噪声等术语。",
    "工程项目": "涉及关键路径、网络计划、挣值分析、里程碑、甘特图、风险矩阵等术语。",
    "工程伦理": "涉及工程风险、责任伦理、利益冲突、公众安全、职业规范等术语。",
    "习近平": "涉及新时代、中国式现代化、高质量发展、共同富裕、全过程人民民主等表述。",
}


def hotwords_for(course):
    for k, words in SHORT_PROMPTS.items():
        if k in str(course):
            return words
    return ""


def log(*a):
    print(*a, flush=True)


def setup_cuda_dlls():
    """把 pip 安装的 CUDA 运行库目录加入 DLL 搜索路径。"""
    try:
        import nvidia
        roots = list(getattr(nvidia, "__path__", []))
        for root in roots:
            for d in glob.glob(os.path.join(root, "**", "bin"), recursive=True):
                if os.path.isdir(d):
                    try:
                        os.add_dll_directory(d)
                    except Exception:
                        pass
                    os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
    except Exception as e:
        log("  CUDA DLL 路径设置跳过:", str(e)[:120])


def load_model(name, prefer):
    """加载模型；用一小段静音做推理探针，确认 CUDA 真的可用。"""
    import numpy as np
    from faster_whisper import WhisperModel
    global MODEL, DEVICE
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    if prefer != "cpu":
        try:
            m = WhisperModel(name, device="cuda", compute_type="float16")
            list(m.transcribe(np.zeros(16000, dtype=np.float32), language="zh",
                              beam_size=1, vad_filter=False)[0])
            MODEL, DEVICE = m, "cuda"
            log("识别模型: %s / GPU (CUDA float16)" % name)
            return
        except Exception as e:
            log("  GPU 不可用，回退 CPU：%s" % str(e)[:160])
    MODEL = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=12)
    DEVICE = "cpu"
    log("识别模型: %s / CPU (int8)" % name)


def decode_audio(path):
    """用 ffmpeg 解码成 16k 单声道 float32，绕开 PyAV 版本兼容问题。"""
    import numpy as np
    raw = subprocess.check_output([
        FFMPEG, "-v", "error", "-i", str(path),
        "-f", "f32le", "-acodec", "pcm_f32le", "-ac", "1", "-ar", "16000", "-",
    ])
    return np.frombuffer(raw, dtype="<f4").astype(np.float32)


def get_camera_urls(rp):
    d = H.api("/cp/courseInfo/video/getVideoDownloadUrl", {"id": rp, "userId": H.TOKEN})
    if isinstance(d, str):
        try:
            d = json.loads(d)
        except Exception:
            return {}
    if not isinstance(d, dict):
        return {}
    d = d.get("downPath", d) if isinstance(d.get("downPath", None), (dict, list)) else d
    return {str(k): v for k, v in d.items() if isinstance(v, str) and v.startswith("http")}


def download_camera(url, dest, tag=""):
    """固定文件名 + tag 标记复用：既不累积大文件，也无需删除任何文件。"""
    tagfile = Path(str(dest) + ".tag")
    cur = tagfile.read_text(encoding="utf-8") if tagfile.exists() else ""
    if dest.exists() and dest.stat().st_size > 0 and cur == tag:
        log("    已存在，复用:", dest.name)
        return dest
    H.download_file(url, dest)
    tagfile.write_text(tag, encoding="utf-8")
    return dest


def keep_copy(src, cname, base, camera):
    """需要保留原始视频时另存一份，不覆盖、不删除已有文件。"""
    import shutil
    d = ROOT / "videos" / cname
    d.mkdir(parents=True, exist_ok=True)
    dst = d / ("%s_%s.mp4" % (base, H.safe_name(camera, 20)))
    if not dst.exists():
        shutil.copyfile(src, dst)
    return dst


def extract_audio(mp4, mp3):
    if mp3.exists() and mp3.stat().st_size > 0:
        log("    音频已存在，复用:", mp3.name)
        return mp3
    mp3.parent.mkdir(parents=True, exist_ok=True)
    subprocess.check_call([
        FFMPEG, "-y", "-v", "error", "-i", str(mp4),
        "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(mp3),
    ])
    return mp3


def srt_time(sec):
    ms = int(sec * 1000)
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return "%02d:%02d:%02d,%03d" % (h, m, s, ms)


def hms(sec):
    sec = int(sec)
    return "%02d:%02d:%02d" % (sec // 3600, (sec % 3600) // 60, sec % 60)


def transcribe(mp3, json_path, srt_path, course=""):
    if json_path.exists() and srt_path.exists():
        segs = json.loads(json_path.read_text(encoding="utf-8"))
        log("    转写已存在，复用: %d 段" % len(segs))
        return segs
    audio = decode_audio(mp3)
    log("    音频 %.1f 分钟，开始本地转写（%s）..." % (len(audio) / 16000 / 60, DEVICE))
    words = hotwords_for(course)
    prompt = "以下是一段《%s》大学课堂录音。" % course
    if words:
        prompt += words
    t = time.time()
    iterator, info = MODEL.transcribe(
        audio, language="zh", beam_size=5, vad_filter=True,
        condition_on_previous_text=False, initial_prompt=prompt,
    )
    segs = []
    for s in iterator:
        txt = s.text.strip()
        if txt:
            segs.append({"start": round(s.start, 2), "end": round(s.end, 2), "text": txt})
    log("    转写完成：%d 段，耗时 %.1f 秒" % (len(segs), time.time() - t))
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(segs, ensure_ascii=False, indent=1), encoding="utf-8")
    srt_path.write_text("\n".join(
        "%d\n%s --> %s\n%s\n" % (i, srt_time(s["start"]), srt_time(s["end"]), s["text"])
        for i, s in enumerate(segs, 1)), encoding="utf-8")
    return segs


def extract_slides(mp4, slide_dir, timeline_path, step, threshold):
    """
    每 step 秒取一帧做画面差异去重，再按时间点抽高清 PPT 页。
    第一遍走 rawvideo 管道，不产生任何临时文件，也不删除文件。
    """
    import numpy as np
    if timeline_path.exists():
        tl = json.loads(timeline_path.read_text(encoding="utf-8"))
        log("    PPT 已抽取，复用: %d 页" % len(tl))
        return tl
    slide_dir.mkdir(parents=True, exist_ok=True)
    w, h = 80, 45
    raw = subprocess.check_output([
        FFMPEG, "-y", "-v", "error", "-i", str(mp4),
        "-vf", "fps=1/%d,scale=%d:%d,format=gray" % (step, w, h),
        "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ])
    count = len(raw) // (w * h)
    frames = np.frombuffer(raw[:count * w * h], dtype=np.uint8).reshape(count, w * h)
    prev, keep_list = None, []
    for i in range(count):
        px = frames[i].astype(np.int16)
        if prev is None:
            keep_list.append((i, 0.0))
            prev = px
            continue
        diff = float(np.abs(px - prev).mean())
        if diff > threshold:
            keep_list.append((i, diff))
            prev = px
    timeline = []
    for n, (i, diff) in enumerate(keep_list, 1):
        t, name = i * step, "slide_%03d.jpg" % n
        out = slide_dir / name
        try:
            subprocess.check_call([
                FFMPEG, "-y", "-v", "error", "-ss", str(t), "-i", str(mp4),
                "-frames:v", "1", "-vf", "scale=800:-1", "-q:v", "4", str(out),
            ])
        except Exception:
            continue
        if not out.exists() or out.stat().st_size == 0:
            continue
        timeline.append({"page": len(timeline) + 1, "t": t, "time": hms(t),
                         "file": name, "diff": round(diff, 1)})
    timeline_path.parent.mkdir(parents=True, exist_ok=True)
    timeline_path.write_text(json.dumps(timeline, ensure_ascii=False, indent=1), encoding="utf-8")
    log("    PPT 抽帧 %d -> 去重 %d 页（无临时文件）" % (count, len(timeline)))
    return timeline


def build_note(v, segs, slides, audio_camera, md_path, slide_rel):
    cname = str(v.get("_course", "未命名课程"))
    title = str(H.pick(v, "rpName", default="课次"))
    head = [
        "# %s | %s" % (cname, title), "",
        "- 授课教师：%s" % H.pick(v, "teacherName", default="未标注"),
        "- 上课教室：%s" % H.pick(v, "roomName", default="未标注"),
        "- 日期：%s" % H.pick(v, "date_time", default=""),
        "- 音频来源：%s 机位（本地离线转写）" % audio_camera,
        "- PPT 来源：课件机位，共 %d 页" % len(slides),
        "- 逐字稿：%d 段" % len(segs), "",
        "> 内部资料，仅限个人学习使用，请勿外传。", "",
        "## 课堂笔记（PPT 页面 + 逐字稿，按时间轴对齐）", "",
    ]
    lines = list(head)
    si = 0
    for p in slides:
        t = p["t"]
        # 输出这一页 PPT 之前的所有逐字稿
        while si < len(segs) and segs[si]["start"] < t:
            s = segs[si]
            lines.append("[%s] %s" % (hms(s["start"]), s["text"]))
            si += 1
        lines += ["", "### [%s] 第 %d 页 PPT" % (p["time"], p["page"]), "",
                  "![第 %d 页](%s/%s)" % (p["page"], slide_rel, p["file"]), ""]
    while si < len(segs):
        s = segs[si]
        lines.append("[%s] %s" % (hms(s["start"]), s["text"]))
        si += 1
    text = "\n".join(lines) + "\n"
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(text, encoding="utf-8")
    return text


def main():
    ap = argparse.ArgumentParser(description="录播课 -> 声音 + PPT + 逐字稿流水线")
    ap.add_argument("--all", action="store_true", help="处理全部视频")
    ap.add_argument("--limit", type=int, default=1, help="处理前 N 个视频（默认 1）")
    ap.add_argument("--course", default="", help="只处理名称包含该关键词的课程")
    ap.add_argument("--model", default="small", help="small / medium / large-v3")
    ap.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"])
    ap.add_argument("--audio-camera", default="课件",
                    help="取声音的机位：课件（默认，单文件最省） / 老师（识别最准） / 学生")
    ap.add_argument("--keep-video", action="store_true", help="保留下载的原始 mp4")
    ap.add_argument("--slide-step", type=int, default=5, help="PPT 抽帧间隔（秒）")
    ap.add_argument("--slide-threshold", type=float, default=6.0, help="画面变化阈值")
    ap.add_argument("--force", action="store_true", help="忽略断点重新处理")
    args = ap.parse_args()

    H.load_token()
    setup_cuda_dlls()
    videos = H.load_json(OUT / "videos.json", None)
    if videos is None:
        log("请先运行: python hubu_export.py videos")
        sys.exit(2)
    if args.course:
        videos = [v for v in videos if args.course in str(v.get("_course", ""))]
    if not args.all and args.limit:
        videos = videos[:args.limit]
    log("待处理 %d 个视频；音频机位=%s，模型=%s" % (len(videos), args.audio_camera, args.model))

    state = H.load_json(STATE, {"done": []})
    done = set() if args.force else set(state.get("done", []))
    TMP.mkdir(parents=True, exist_ok=True)
    corpus, index_rows = [], []
    failed = []

    for i, v in enumerate(videos, 1):
        rp = str(H.pick(v, "rpId", "rp_id", "id"))
        cname = H.safe_name(v.get("_course", "未命名课程"))
        title = H.safe_name(H.pick(v, "rpName", default="video"), 60)
        base = "%03d_%s" % (i, title)
        log("\n[%d/%d] %s / %s" % (i, len(videos), cname, title))
        note_md = NOTES / cname / (base + ".md")
        if rp in done and note_md.exists() and not args.force:
            log("    已完成，跳过")
            corpus.append(note_md.read_text(encoding="utf-8"))
            index_rows.append("| %d | %s | %s | [笔记](notes/%s/%s.md) |" % (i, cname, title, cname, base))
            continue
        try:
            urls = get_camera_urls(rp)
            a_key = next((k for k in urls if args.audio_camera in k), None)
            p_key = next((k for k in urls if "课件" in k), None)
            if not a_key or not p_key:
                raise RuntimeError("未找到所需机位，可用: %s" % list(urls))

            mp3 = AUDIO / cname / (base + ".mp3")
            slide_dir = SLIDES / cname / base
            timeline_path = slide_dir / "timeline.json"
            need_audio = not mp3.exists()
            need_slides = not timeline_path.exists()

            if a_key == p_key:
                # 轻量模式：课件机位一个 mp4 同时提供声音和 PPT，只下 128MB 左右
                mp4 = TMP / "_src.mp4"
                if need_audio or need_slides:
                    log("    单文件模式：%s 机位同时提供音频与 PPT" % a_key)
                    download_camera(urls[a_key], mp4, rp)
                    if need_audio:
                        extract_audio(mp4, mp3)
                    if need_slides:
                        slides = extract_slides(mp4, slide_dir, timeline_path,
                                                args.slide_step, args.slide_threshold)
                    if args.keep_video:
                        keep_copy(mp4, cname, base, a_key)
            else:
                # 高质模式：音频机位 + 课件机位分别下载
                if need_audio:
                    mp4a = TMP / "_audio.mp4"
                    download_camera(urls[a_key], mp4a, rp)
                    extract_audio(mp4a, mp3)
                    if args.keep_video:
                        keep_copy(mp4a, cname, base, a_key)
                if need_slides:
                    mp4p = TMP / "_ppt.mp4"
                    download_camera(urls[p_key], mp4p, rp)
                    slides = extract_slides(mp4p, slide_dir, timeline_path,
                                            args.slide_step, args.slide_threshold)
                    if args.keep_video:
                        keep_copy(mp4p, cname, base, p_key)
            if not need_audio:
                log("    音频已存在，复用:", mp3.name)
            if not need_slides:
                slides = json.loads(timeline_path.read_text(encoding="utf-8"))

            if MODEL is None:
                load_model(args.model, args.device)
            segs = transcribe(mp3, TRANS / cname / (base + ".json"),
                              TRANS / cname / (base + ".srt"), cname)

            slide_rel = "../../slides/%s/%s" % (cname, base)
            text = build_note(v, segs, slides, a_key, note_md, slide_rel)
            corpus.append(text)
            index_rows.append("| %d | %s | %s | [笔记](notes/%s/%s.md) |" % (i, cname, title, cname, base))
            done.add(rp)
            H.save_json(STATE, {"done": sorted(done)})
            log("    完成 -> %s" % note_md)
        except KeyboardInterrupt:
            raise
        except Exception as e:
            log("    失败: %s" % str(e)[:300])
            failed.append({"rpId": rp, "course": cname, "title": title, "error": str(e)[:300]})
            H.save_json(OUT / "pipeline_failed.json", failed)

    (OUT / "index.md").write_text(
        "# 课程笔记索引（声音 + PPT + 逐字稿）\n\n已完成 %d / %d 个视频，失败 %d 个。\n\n"
        "| # | 课程 | 课次 | 笔记 |\n|---|---|---|---|\n%s\n\n生成时间：%s\n\n"
        "> 内部资料，仅限个人学习使用，请勿外传。\n" % (
            len(index_rows), len(videos), len(failed), "\n".join(index_rows),
            time.strftime("%Y-%m-%d %H:%M:%S")), encoding="utf-8")
    (OUT / "全部课程_AI语料.md").write_text("\n\n" + "=" * 90 + "\n\n".join(corpus), encoding="utf-8")
    log("\n完成 %d 个，失败 %d 个。笔记目录: %s" % (len(index_rows), len(failed), NOTES))
    log("汇总索引: %s" % (OUT / "index.md"))
    log("AI 语料: %s" % (OUT / "全部课程_AI语料.md"))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("\n已中断，进度已保存，重跑会自动续传。")
