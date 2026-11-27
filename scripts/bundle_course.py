# -*- coding: utf-8 -*-
"""把一门课的全部资料打成 zip：笔记、逐字稿、原始音频、笔记引用的 PPT 截图。

用法：
  python bundle_course.py 锁相技术
  python bundle_course.py 微机原理与应用 --doc 00_考点精讲.md
  python bundle_course.py 通信原理 --out D:/通信原理.zip

目录结构与 out/ 保持一致，因此笔记里的 ../../slides/... 相对链接解压后仍可用。
打包完成后会自动校验每份笔记引用的图片是否都在包内。
"""
import argparse
import json
import pathlib
import re
import sys
import time
import zipfile

import hubu_export as H

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "out"
AUDIO = ROOT / "audio"
SLIDES = OUT / "slides"
NOTES = OUT / "notes"
TRANS = OUT / "transcripts"

READ_ME = """{course} 课程资料
{line}

notes/{course}/   每节课的笔记（Markdown），含逐字稿与 PPT 插图
transcripts/            逐字稿：.json 为带时间戳分段，.srt 可挂播放器当字幕
audio/                  每节课的原始录音（mp3，48kbps 单声道）
slides/                 笔记引用的 PPT 截图，按课次分目录

笔记里的图片使用相对路径（../../slides/...），保持 notes 与 slides 在同一层即可正常显示。

课次编号沿用平台顺序，例如 149 表示第 149 个录播。
{extra}"""


def course_rows(course):
    videos = json.loads((OUT / "videos.json").read_text(encoding="utf-8"))
    rows = []
    for i, v in enumerate(videos, 1):
        if v.get("_course") != course:
            continue
        base = "%03d_%s" % (i, H.safe_name(H.pick(v, "rpName", default=""), 60))
        rows.append((i, base, str(H.pick(v, "rpId", "rp_id", "id"))))
    return rows


def empty_titles():
    p = OUT / "empty_lectures.json"
    if not p.exists():
        return []
    data = json.loads(p.read_text(encoding="utf-8"))
    data = list(data.values()) if isinstance(data, dict) else data
    return [str(x.get("title") or x.get("base") or "") for x in data if isinstance(x, dict)]


def main():
    ap = argparse.ArgumentParser(description="课程资料打包")
    ap.add_argument("course")
    ap.add_argument("--out", default="", help="输出 zip 路径，默认 out/<课程>_<日期>.zip")
    ap.add_argument("--doc", action="append", default=[],
                    help="额外包含笔记目录里的文档，如 00_考点精讲.md，可多次指定")
    ap.add_argument("--no-audio", action="store_true", help="不打包原始音频，体积可减小约 90%%")
    args = ap.parse_args()

    course = args.course
    rows = course_rows(course)
    if not rows:
        print("没有找到课程：", course)
        sys.exit(2)

    emp = set(empty_titles())
    empty_hits = [base[:3] for _, base, _ in rows if base in emp]
    extra = ""
    if empty_hits:
        extra = "%s 等 %d 节三个机位均无声音，属空录制，笔记中已注明。\n" % (
            "、".join(empty_hits), len(empty_hits))

    readme = READ_ME.format(course=course, line="=" * (len(course) + 5), extra=extra)
    zp = pathlib.Path(args.out) if args.out else OUT / ("%s_%s.zip" % (course, time.strftime("%Y%m%d")))
    zp.parent.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    count = 0
    missing = []
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        z.writestr("%s/目录说明.txt" % course, readme)
        for doc in args.doc:
            src = NOTES / course / doc
            if src.exists():
                z.write(src, "%s/%s" % (course, doc))
                count += 1
            else:
                missing.append(str(src))
        for _, base, _ in rows:
            items = [
                (NOTES / course / (base + ".md"), "notes/%s/%s.md" % (course, base)),
                (TRANS / course / (base + ".json"), "transcripts/%s/%s.json" % (course, base)),
                (TRANS / course / (base + ".srt"), "transcripts/%s/%s.srt" % (course, base)),
            ]
            if not args.no_audio:
                items.append((AUDIO / course / (base + ".mp3"), "audio/%s/%s.mp3" % (course, base)))
            for src, arc in items:
                if src.exists():
                    stored = src.suffix.lower() in (".mp3", ".jpg", ".jpeg", ".png")
                    z.write(src, "%s/%s" % (course, arc),
                            compress_type=zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED)
                    count += 1
                else:
                    missing.append(str(src))
            d = SLIDES / course / base
            if d.exists():
                for f in sorted(d.iterdir()):
                    if not f.is_file():
                        continue
                    stored = f.suffix.lower() in (".jpg", ".jpeg", ".png")
                    z.write(f, "%s/slides/%s/%s/%s" % (course, course, base, f.name),
                            compress_type=zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED)
                    count += 1

    size = zp.stat().st_size / 1048576
    print("打包 %d 个文件，%.1f MB，用时 %.0f 秒" % (count, size, time.time() - t0))
    if missing:
        print("缺失 %d 个文件：" % len(missing))
        for m in missing[:10]:
            print("  ", m)

    with zipfile.ZipFile(zp) as z:
        names = set(z.namelist())
        notes = [x for x in names if x.startswith("%s/notes/" % course) and x.endswith(".md")]
        broken = []
        for nm in notes:
            text = z.read(nm).decode("utf-8")
            for link in re.findall(r"!\[[^\]]*\]\(([^)]+)\)", text):
                parts = []
                for seg in pathlib.PurePosixPath(nm).parent.joinpath(link).as_posix().split("/"):
                    if seg == "..":
                        parts.pop()
                    elif seg not in ("", "."):
                        parts.append(seg)
                if "/".join(parts) not in names:
                    broken.append((nm, link))
        print("包内：笔记 %d / json %d / srt %d / mp3 %d / 图片 %d" % (
            len(notes),
            sum(1 for x in names if "transcripts" in x and x.endswith(".json")),
            sum(1 for x in names if x.endswith(".srt")),
            sum(1 for x in names if x.endswith(".mp3")),
            sum(1 for x in names if x.lower().endswith((".jpg", ".jpeg", ".png")))))
        print("图片引用失效：%d 处" % len(broken))
        for b in broken[:5]:
            print("  ", b)
    print("输出：", zp)


if __name__ == "__main__":
    main()
