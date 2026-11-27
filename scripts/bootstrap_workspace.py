# -*- coding: utf-8 -*-
"""按 exams.json 铺开期末资料工作区：样式、公式组件、页面骨架、入口页。

用法：
    python bootstrap_workspace.py --workdir <期末考前资料> --config exams.json
    python bootstrap_workspace.py --workdir <...> --config exams.json --entry-only

已存在的 index.html 不会被覆盖（避免抹掉写好的正文），只补 assets。
"""
import argparse, json, os, shutil, sys

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = os.path.join(SKILL, "assets", "site")

FORM_LABEL = {
    "exam-close": "闭卷",
    "exam-open": "开卷",
    "quiz": "随堂 · 考察课",
    "report": "课程报告",
    "lab": "上机考核",
}


def ensure_assets(course_dir):
    css_dir = os.path.join(course_dir, "assets", "css")
    ven_dir = os.path.join(course_dir, "assets", "vendor")
    os.makedirs(css_dir, exist_ok=True)
    os.makedirs(ven_dir, exist_ok=True)
    for src, dst in [
        (os.path.join(SITE, "style.css"), os.path.join(css_dir, "style.css")),
        (os.path.join(SITE, "vendor", "tex-svg.js"), os.path.join(ven_dir, "tex-svg.js")),
    ]:
        if not os.path.exists(dst):
            shutil.copy2(src, dst)


def fill_skeleton(path, c):
    tpl = open(os.path.join(SITE, "skeleton.html"), encoding="utf-8").read()
    rep = {
        "{{课程名}}": c["name"],
        "{{副标题}}": c.get("subtitle", "系统精讲"),
        "{{眉标，如：期末精讲 · 独立成册}}": c.get("kicker", "期末精讲 · 独立成册"),
        "{{主标题}}": c.get("h1", c["name"] + "：系统精讲"),
        "{{两句话说明这门课的主线，不要写「这份资料怎么用」。}}": c.get("lede", "待补主线。"),
        "{{开卷/闭卷/随堂/报告/上机}}": FORM_LABEL.get(c["assessment"], c["assessment"]),
        "{{如 平时30% + 期末70%}}": c.get("weight", "待补"),
        "{{如 画框图 · 说作用 · 算相差}}": c.get("question_form", "待补"),
        "{{分组名，如：精讲目录}}": "精讲目录",
        "{{首节标题}}": "考核方式与题目形态",
        "{{第二节标题}}": "待补",
        "{{考核形式}}": FORM_LABEL.get(c["assessment"], c["assessment"]),
        "{{一句话定位}}": c.get("scope", "")[:24],
        "{{考核方式与题目形态}}": "考核方式与题目形态",
        "{{第一章标题}}": "待补",
        "{{小节}}": "待补",
        "{{正文。行内公式 $x$，块级用 &lt;div class=\"fml\"&gt;$$…$$&lt;/div&gt;。}}": "待补正文。",
        "{{…}}": "待补。",
    }
    for k, v in rep.items():
        tpl = tpl.replace(k, v)
    open(path, "w", encoding="utf-8").write(tpl)


def build_entry(workdir, cfg):
    tpl = open(os.path.join(SITE, "entry_template.html"), encoding="utf-8").read()
    courses = [c for c in cfg["courses"] if not c.get("archived")]
    dated = sorted([c for c in courses if c.get("date")], key=lambda x: x["date"])
    undated = [c for c in courses if not c.get("date")]
    ordered = dated + undated

    cards = []
    for i, c in enumerate(ordered, 1):
        label = FORM_LABEL.get(c["assessment"], c["assessment"])
        date = c.get("date")
        badge = ('<span class="no">%s</span>' % date[5:].replace("-", "/")) if date else ""
        cd = ('<span class="cd" data-d="%s"></span>' % date) if date else ""
        cls = "form" if date else "form solo"
        desc = c.get("card_desc") or c.get("scope") or ""
        cards.append(
            '    <a class="card" href="%s/index.html">\n'
            '      %s<span class="%s">%s</span>\n'
            '      <h2>%d　%s</h2>\n'
            '      <p class="desc">%s</p>\n'
            '      %s\n'
            '    </a>' % (c["key"], badge, cls, label, i, c["name"], desc, cd)
        )

    rep = {
        "{{TITLE}}": cfg.get("title", "期末复习入口"),
        "{{KICKER}}": cfg.get("kicker", "Course Studio · 期末冲刺"),
        "{{H1}}": cfg.get("h1", "期末 %d 门课" % len(ordered)),
        "{{LEDE}}": cfg.get("lede", "按开考时间排；每册自成体系，可单独打开、单独打印。"),
        "{{CARDS}}": "\n\n".join(cards),
    }
    out = tpl
    for k, v in rep.items():
        out = out.replace(k, v)
    open(os.path.join(workdir, "index.html"), "w", encoding="utf-8").write(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--entry-only", action="store_true")
    a = ap.parse_args()

    workdir = os.path.abspath(a.workdir)
    cfg = json.load(open(a.config, encoding="utf-8"))
    os.makedirs(workdir, exist_ok=True)

    if not a.entry_only:
        for c in cfg["courses"]:
            if c.get("archived"):
                continue
            d = os.path.join(workdir, c["key"])
            os.makedirs(d, exist_ok=True)
            ensure_assets(d)
            p = os.path.join(d, "index.html")
            if os.path.exists(p):
                print("保留已有：", os.path.relpath(p, workdir))
            else:
                fill_skeleton(p, c)
                print("新建骨架：", os.path.relpath(p, workdir))

    build_entry(workdir, cfg)
    print("入口页：", os.path.join(workdir, "index.html"))


if __name__ == "__main__":
    main()
