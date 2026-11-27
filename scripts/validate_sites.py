# -*- coding: utf-8 -*-
"""静态校验：链接、锚点、公式、标签配平、禁用词、控制字符。

用法：
    python validate_sites.py --workdir <期末考前资料>            # 校验入口页 + 全部课程
    python validate_sites.py --workdir <...> --only 04_锁相技术   # 只校验一门

退出码 0 = 全部通过；1 = 有问题（详见输出）。
"""
import argparse, glob, os, re, sys

BAD = [
    # 元话语 / 说明性废话
    "老师说", "老师强调", "可以直接抄到卷面上", "怎么用这份资料", "这份资料怎么读",
    "建议先顺读", "本节怎么用", "保命写法", "一个符号定生死",
    # ASR 残渣
    "逐字稿", "老师 明确", "待确认", "存疑", "回听", "置信度", "课次 ",
    "[推断]", "[通用知识]", "[老师原话]",
]

TAGS = ("div", "table", "details", "pre", "svg", "main", "aside", "ol", "ul")


def check(p):
    s = open(p, encoding="utf-8", errors="replace").read()
    d = os.path.dirname(p)
    bad = []

    # 1 断链
    for m in re.finditer(r'(?:href|src)="([^"#][^"]*)"', s):
        u = m.group(1)
        if u.startswith(("http://", "https://", "mailto:", "data:")):
            continue
        u = u.split("?")[0].split("#")[0]
        if u and not os.path.exists(os.path.normpath(os.path.join(d, u))):
            bad.append("断链 " + u)

    # 2 锚点
    ids = set(re.findall(r'\bid="([^"]+)"', s))
    for a in re.findall(r'href="#([^"]+)"', s):
        if a and a not in ids:
            bad.append("锚点缺失 #" + a)

    # 3 关键依赖
    if "window.MathJax" in s and "tex-svg.js" not in s:
        bad.append("缺本地公式组件")
    has_print = "@media print" in s
    if not has_print:
        for m in re.finditer(r'href="([^"]+\.css)"', s):
            cp = os.path.normpath(os.path.join(d, m.group(1)))
            if os.path.exists(cp) and "@media print" in open(cp, encoding="utf-8", errors="replace").read():
                has_print = True
                break
    if not has_print:
        bad.append("缺打印样式")

    # 4 公式
    if s.count("$$") % 2:
        bad.append("$$ 不成对")
    if "$" in s and s.count("$") % 2:
        bad.append("$ 数量为奇数（可能未成对）")
    if "\\dfrac" in s:
        bad.append("出现 \\dfrac（行内会拉伸）")

    # 5 标签配平
    for t in TAGS:
        o = len(re.findall(r"<%s[\s>]" % t, s))
        c = s.count("</%s>" % t)
        if o != c:
            bad.append(f"<{t}> {o}/{c} 不平")

    # 6 控制字符（Python 非 raw 字符串写文件时的典型事故）
    for ch, name in (("\t", "TAB"), ("\f", "换页符"), ("\x08", "退格符")):
        if ch in s:
            bad.append(f"含 {name} ×{s.count(ch)}（多半是 \\t \\f 被转义）")

    # 7 禁用词
    hits = [w for w in BAD if w in s]
    if hits:
        bad.append("禁用词 " + "/".join(hits))

    # 8 SVG 里的 $ 与 <sub>
    for m in re.finditer(r"<svg[\s\S]*?</svg>", s):
        if "$" in m.group(0):
            bad.append("SVG 内出现 $")
            break
    for m in re.finditer(r"<svg[\s\S]*?</svg>", s):
        if "<sub>" in m.group(0) or "<sup>" in m.group(0):
            bad.append("SVG 内出现 <sub>/<sup>")
            break

    return bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--only", default="", help="只校验名字包含该串的目录")
    a = ap.parse_args()

    root = os.path.abspath(a.workdir)
    pages = [p for p in glob.glob(os.path.join(root, "**", "*.html"), recursive=True)
             if "_旧版归档" not in p and "_work" not in p and "node_modules" not in p]
    if a.only:
        pages = [p for p in pages if a.only in p]

    total, bad_n = 0, 0
    print("=" * 70)
    for p in sorted(pages):
        total += 1
        bad = check(p)
        rel = os.path.relpath(p, root)
        if bad:
            bad_n += 1
            print(f"⚠ {rel}")
            for x in bad[:6]:
                print("    -", x)
        else:
            print(f"✓ {rel}")
    print("=" * 70)
    print(f"页面 {total} | 有问题 {bad_n}")
    sys.exit(0 if bad_n == 0 else 1)


if __name__ == "__main__":
    main()
