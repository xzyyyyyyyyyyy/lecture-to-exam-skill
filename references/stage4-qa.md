# 阶段四：验收与出口

三关：静态 → 浏览器 → 打印。任一关不过，不要交给用户。

## 0. 准备浏览器校验环境（一次）

```bash
cd <workdir>/_qa
npm init -y && npm i playwright@1.65.1
npx playwright install chromium
cp $SKILL_DIR/scripts/qa/*.js .
```

不要用 Edge / Chrome 的 `--headless --dump-dom`：Windows 上经常返回空输出（rc=0、stdout 为空），会让人误以为页面没问题。用 Playwright 自带的 Chromium。

## 1. 静态校验

```bash
python $SKILL_DIR/scripts/validate_sites.py --workdir <workdir>
```

逐页检查：断链、锚点、`tex-svg.js`、打印样式、`$$` 与 `$` 成对、`\dfrac`、标签配平、控制字符、禁用词、SVG 内的 `$` 与 `<sub>`。

目标是 **有问题 0**。任何一条都要修掉再往下走。

**控制字符那一条最容易漏**：用 Python 写中文长文时，如果把画图脚本写成非 raw 字符串，`\theta`→TAB+"heta"、`\frac`→换页符+"rac"、`\beta`→退格+"eta"。这种损坏在源码里看不出来，只在浏览器里报成 `Math input error: Cannot read properties of null`。一旦见到这个报错，先查控制字符，不要先怀疑公式语法。

## 2. 浏览器校验

```bash
node check.js <页面1.html> <页面2.html> ...
```

一次可以传多个页面，输出每页：

```json
{"merr":0,"stretch":0,"maxw":321,"fig":8,"qa":24,"h2":8,"badLinks":0}
```

| 字段 | 含义 | 合格线 |
|---|---|---|
| `merr` | MathJax 渲染错误数 | **必须 0** |
| `stretch` | 公式被拉伸（超出容器宽度）的个数 | **必须 0** |
| `maxw` | 最宽公式的实际像素宽 | 小于正文宽即可，超过要拆行 |
| `fig` | `.fig > svg` 张数 | 与该课 `must_draw` 数量对得上 |
| `qa` | 题卡数 | 速查册应 ≥ 20 |
| `badLinks` | 目录/侧栏里失效的锚点 | **必须 0** |
| `errs` | JS / console 错误数 | **必须 0** |

有 `merr` 时用 `node merr.js <页面>` 定位到具体公式和所在章节；返回 `Cannot read properties of null` 时按上一节的控制字符思路查。

批量跑全部子页（lessons/、exam/、focus/ 等）：

```bash
python - <<'EOF' > list.txt
import glob
for f in sorted(glob.glob(r'<workdir>/**/*.html', recursive=True)):
    if '_旧版归档' not in f: print(f)
EOF
node check.js $(cat list.txt)   # Linux/macOS
```

Windows 下命令行长度有限，把 `list.txt` 传给一个批量脚本按行读。

## 3. 打印校验

```bash
node printwide.js <页面>     # 打印模式下有没有横向溢出（scrollW > clientW 即溢出）
node pdfpages.js <页面>      # 导出 A4 PDF 并打印页数
```

`printwide.js` 必须在 `emulateMedia({media:'print'})` 之后量，直接量视口宽度会得到错误结论（视口 1280px，A4 只有 794px）。

常见溢出源：列数多且带 `style="width:120px"` 的表头。处理方式是给该表加 `class="compact"`（样式表里已定义 6px/9px 内边距）并去掉写死的列宽，不要靠缩小字体硬塞。

页数参考（A4、10 mm 边距、9pt 正文）：

| 产物 | 合理页数 |
|---|---|
| 速查册（开卷） | 10–14 |
| 速查册（随堂） | 8–12 |
| 精讲全册 | 40–90（不打印，只在屏幕上看） |

精讲全册页数远超一叠纸是正常的——它本来不该打印。开卷课必须另出速查册并导 PDF。

## 4. 导出 PDF

```bash
node export_pdf.js <速查册.html> "<输出路径>.pdf"
```

脚本做的事：等 6 秒让 MathJax 渲染完 → 切 print 媒体 → A4、四边 10 mm、`printBackground: true` → 打印页数。

导出后**必须回看三处**：

1. 图有没有被切在两页之间（`.fig` / `.figpair` 要有 `break-inside:avoid`）
2. 表格跨页时表头有没有重复（`thead{display:table-header-group}` 已在样式表里）
3. 最后一页是不是只有一两行（孤行，调前一段的间距把它拉回来）

## 5. 交付前清单

- [ ] 静态校验 0 问题
- [ ] 浏览器校验：`merr` / `stretch` / `badLinks` / `errs` 全 0
- [ ] `fig` 数量 ≥ `must_draw` 数量，且每张图都有图注
- [ ] 每门课的 `assets/` 独立可拷走（把某门课整个文件夹挪到别处还能打开）
- [ ] 速查册的「课堂提问」条目数与 digest 里的问数一致，没有只写两项就断的答案
- [ ] 开卷课已导出 PDF，页数在合理区间
- [ ] 入口页按考试日期排序，倒计时是 JS 现算而非写死
