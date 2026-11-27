---
name: lecture-to-exam-kit
description: 把课程平台录播（湖北大学 zhjs.hubu.edu.cn 等）一路做成期末复习资料的完整流水线：引导用户取登录 Cookie、按学期选课、登记开卷/闭卷与考试日期，批量下载录播并用本地 Whisper 转成逐字稿，再提炼考点、生成可打印的课程站点与考前速查册，最后导出 A4 PDF。当用户说「把录播做成复习资料」「下载课程回放」「整理期末重点」「做一份能带进考场的速查」「按考点出打印版」时使用。
agent_created: true
---

# 从录播到考场速查

一条流水线，五个阶段：**取登录态 → 选课 → 抓取转写 → 提炼考点 → 成稿与导出**。
每阶段有明确交付物，上一阶段验收不过不进入下一阶段。

## 什么时候用

- 用户要把某门课的全部录播做成可复习的材料
- 用户已有逐字稿，只要「按考点整理成能带进考场的东西」
- 用户要在期末前按考试日期排出复习顺序

只要其中一段，就从对应阶段接入，不必从头跑。

## 分步交互（关键）

**不要一次问完所有问题。** 每轮最多 4 个问题，拿到答案再进下一步。用户第一次开口时，只做第 0 步。

### 第 0 步：先问清「抓哪些、怎么考」

第一轮问（2–3 个问题）：

1. **平台与学期**——是不是湖北大学课程平台？这学期是哪一学期？
2. **要处理哪几门课**——先拉 `courses` 清单再让用户勾，不要凭课表猜
3. **材料在不在手上**——录播还没下，还是已经有逐字稿了

### 第 1 步：取登录态（脚本代劳，用户只走一遍登录）

**不要教用户按 F12 复制 Cookie。** 直接起一个可见的浏览器窗口，让用户在里面登录，脚本自己取：

```bash
python login_capture.py --workdir <crawl_dir>
```

对用户只说一句：**「会弹出一个浏览器窗口，你先登录统一身份认证，然后进『智慧情缘』点【智慧教育平台】，再点【课程平台】，到能看到『我的课程』就行，窗口会自动关掉。」**

入口必须走统一认证（`sso.hubu.edu.cn/lyuapServer/login?service=…`），**课程平台自己的 `6440/coursePlatform/#/login` 登不出可用会话**，443 端口只是 nginx 默认页。完整三级跳见 `references/stage1-capture.md` 第 1.0 节。

脚本行为：打开统一认证页 → 轮询所有域的 `course_token` 候选 → 逐个调 `/cp/course/getTimeList` 校验 → 通了才写 `config.json` → 关窗。登录态存在 `<crawl_dir>/.browser`，下次通常只需点两下入口。

失败时看 `<crawl_dir>/login_fail.png` 判断卡在哪一级；仍不行退回 `references/stage1-capture.md` 第 1.2 节的手工方式。不要反复盲试。

### 第 2 步：登记考核信息

课程清单确认后，第二轮用表格一次问清：

| 课程 | 开卷/闭卷 | 考试日期 | 范围边界 |
|---|---|---|---|

补齐 `exams.json`（模板见 `assets/exams.example.json`）。`assessment` 五选一：`exam-close` / `exam-open` / `quiz` / `report` / `lab`。

**这一步不能省。** 形态决定后面写什么：闭卷要「能默写的清单」，开卷要「查得到的索引」，随堂考要「课堂提问全清单」，报告课根本不考知识。写错形态等于白做，见 `references/exam-formats.md`。

### 第 3 步：确认产出形态

第三轮问（1–2 个问题）：

- 要不要 **A4 打印版 PDF**（开卷课强烈建议要）
- 有没有**必须带进考场的限制**（能不能带本子、能不能带 A4、能不能用电脑）

到这里才开始动手，避免边问边改。

## 阶段一：抓取与转写

完整操作见 `references/stage1-capture.md`。要点：

```bash
python hubu_export.py courses
python hubu_export.py videos --append --dry-run
python hubu_export.py videos --append
python hubu_parallel.py --all --prep 3 --asr 2
python audio_health.py audit
```

- `videos` 必须带 `--append`，否则历史编号整体错位
- 转写慢（GPU 约 40 秒/节），长任务用后台运行，不要卡在前台等
- 空录制课次（三机位前 2 分钟 RMS < 0.001）换源无效，笔记里写明即可
- 验收：每节都有 `.md/.json/.srt/.mp3/timeline.json`，`pipeline_failed.json` 为空

## 阶段二：提炼考点

完整方法见 `references/stage2-distill.md`。要点：

1. 先用关键词脚本把「老师说考什么」的段落筛出来，**不要通读全部逐字稿**
2. 课程数 ≥ 2 时并行派只读子代理，一门一个，每个产出 `_work/digest/<课程>.md`
3. digest 五节固定：考什么（原话）/ 新增考点 / 必考例题原题与解答 / 老师反复纠正的点 / 与已有资料的差异
4. 红线：数值只能来自逐字稿或 PPT 截图；标不出课次与时间点的内容删掉；「讲了」不等于「考了」

## 阶段三：成稿

完整规范见 `references/stage3-authoring.md`。先铺骨架：

```bash
python scripts/bootstrap_workspace.py --workdir <期末资料目录> --config exams.json
```

再按考核形态写正文（`references/exam-formats.md` 决定骨架），最后画图：

- 问「画出…框图/波形/星座」的题，图必须跟在答案后
- `must_draw` 里每一张都要有；2×2 小图集按 330 宽重绘，不能缩 680 宽的图
- 速查册目标 10–14 页 A4；精讲全册不打印

体例红线（详见 stage3 第 8 节）：不写「老师说」「怎么用这份资料」「可以直接抄到卷面上」；不编录播里没有的数值；表格里一行一个答案时，问题是三项答案就必须三项都在。

## 阶段四：验收与出口

完整清单见 `references/stage4-qa.md`。三关：

```bash
python scripts/validate_sites.py --workdir <期末资料目录>       # 静态：0 问题
node scripts/qa/check.js <页面...>                              # 浏览器：merr/stretch/badLinks 全 0
node scripts/qa/printwide.js <页面>                             # 打印：无横向溢出
node scripts/qa/export_pdf.js <速查册.html> <输出.pdf>          # 导出 A4
```

浏览器校验依赖 Playwright（`npm i playwright && npx playwright install chromium`）。不要用 Edge/Chrome 的 headless 模式，Windows 上常返回空输出。

`merr` 报 `Cannot read properties of null` 时先查文件里的控制字符（TAB / 换页符 / 退格符）——那是 Python 非 raw 字符串把 `\t \f \b` 转义了，不是公式语法错。

## 工作目录

```
<crawl_dir>/                     阶段一
├── hubu_*.py  audio_health.py  bundle_course.py
├── config.json                  # 登录态，等同凭证：不外发、不截图、不进版本库
└── out/{videos.json,transcripts,notes,slides}

<workdir>/                       阶段三
├── exams.json                   # 课程、形态、日期、范围
├── index.html                   # 入口页，按考试日期排
└── <01_课程>/{index.html, 考前最后一课.html, assets/}
```

## 不要做

- 不要替用户登录、不要让用户把账号密码交出来
- 不要把 `config.json` 的内容打印到终端或写进任何交付物
- 不要在用户还没确认「哪几门、什么形态」时就开始写资料
- 不要把精讲全册当打印件交付——开卷课必须另出速查册并导 PDF

## 更多

- 抓取细节：`references/stage1-capture.md`
- 提炼方法：`references/stage2-distill.md`
- 写稿规范：`references/stage3-authoring.md`
- 验收脚本：`references/stage4-qa.md`
- 五种形态：`references/exam-formats.md`
- 平台接口：`references/api.md`　常见故障：`references/troubleshooting.md`
