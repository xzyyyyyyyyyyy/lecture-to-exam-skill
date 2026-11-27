# lecture-to-exam-kit

把课程平台的录播，一路做成能带进考场的复习资料。

面向「老师把课录在平台上、考前只给一次机会」这类场景：批量下载录播 → 本地 Whisper 转成逐字稿 → 按老师说过的考点提炼 → 生成可打印的课程站点与考前速查册 → 导出 A4 PDF。全程本地处理，音频与登录态不出本机。

最初是为湖北大学课程平台（`zhjs.hubu.edu.cn`）写的，整理阶段的知识与工具与具体平台无关，换平台只需替换抓取脚本、保持 `out/` 的目录约定。

![速查册里的必画图](docs/preview.png)

---

## 它解决什么问题

- **录播看不完**：一学期几十节课，回看要拖进度条。转成带时间戳的逐字稿后可以直接检索。
- **笔记不系统**：课上讲的散落在几十个小时里，不知道哪句是「这个会考」。
- **考前没有能带的东西**：精讲全册打出来 80 页，考场翻不动。需要的是 10 页、按题型排、带图的速查册。
- **取登录态太麻烦**：教人按 F12 复制 Cookie，十个人有八个卡住。

## 五个阶段

```
① 取登录态   起浏览器让用户登录，脚本自己取 Cookie
② 选课       拉课程清单，勾选要处理的课，登记开卷/闭卷与考试日期
③ 抓取转写   下载录播 → 抽 PPT 帧 → 本地 Whisper 转写 → 体检
④ 提炼考点   grep 定位「老师说考什么」→ 并行派子代理产出 digest
⑤ 成稿导出   生成站点与速查册 → 三关校验 → 导 A4 PDF
```

每个阶段都有验收标准，上一阶段不过不进入下一阶段。

## 怎么用：跟 AI 说一句话

这个仓库是一个 **Agent Skill**，不是给人照着敲的脚本集。装好之后你不需要记任何命令——说一句人话，AI 自己会跑完整条流水线。

### 1. 装上（只做一次）

到 [Releases](../../releases/latest) 下载 zip，解压，把 `lecture-to-exam-kit/` 整个目录放进：

- WorkBuddy：`~/.workbuddy/skills/`
- 只想给某个项目用：`<项目>/.workbuddy/skills/`

重开一个会话，它就会被识别。

### 2. 说一句话

照自己的话说就行，例如：

> 把锁相技术的录播整理成能带进考场的速查册

> 帮我把这学期的课都做一遍，锁相 12/1 随堂、微机 12/10 闭卷、微波 12/18 开卷、通信 12/23 开卷

> 我手上已经有逐字稿了，帮我按考点整理成能打印的版本

### 3. 你会被问三件事

AI 不会闷头乱跑。它先确认：

1. **哪几门课**（会先拉一次课程清单让你勾，不凭猜）
2. **每门怎么考**——开卷 / 闭卷 / 随堂 / 报告 / 上机
3. **要不要 A4 打印版 PDF**

这三个答案决定后面写什么，所以它会等你说完才动手。

### 4. 你只需要露面两次

- **登录时**：它弹出一个浏览器窗口，你输学号和密码（脚本不接触、不保存），登录后点两下入口，窗口自己关掉
- **验收时**：看一眼生成的页面和 PDF 对不对

中间那些下载、抽帧、转写、提炼、排版、校验、导 PDF，都是它在跑，不需要你守着。

---

## 想自己动手？

命令都写在 `references/` 里，AI 实际执行的就是这些。排障或想接进自己的流水线时看：

```bash
pip install -r scripts/requirements.txt
python -m playwright install chromium

# 登录（会弹出浏览器，用户在里面登录）
python login_capture.py --workdir .

# 抓取与转写
python hubu_export.py courses
python hubu_export.py videos --append
python hubu_parallel.py --all --prep 3 --asr 2
python audio_health.py audit

# 成稿与验收
python scripts/bootstrap_workspace.py --workdir <资料目录> --config exams.json
python scripts/validate_sites.py --workdir <资料目录>
node scripts/qa/export_pdf.js <速查册.html> <输出.pdf>
```

完整说明见 `references/stage1-capture.md` 到 `stage4-qa.md`。

## 登录那一步在做什么

你不需要懂，但知道大概会安心一点：脚本弹出的窗口是真的浏览器，账号密码直接进学校的认证页，不经过脚本。

平台是三级跳，直接打开业务系统的登录页是拿不到可用会话的：

```
sso.hubu.edu.cn/lyuapServer/login?service=https://one.hubu.edu.cn/shiro-cas
  → 登录（默认微信扫码，输学号密码要先点「账号登录」）
  → one.hubu.edu.cn（智慧情缘）
  → 点【智慧教育平台】→ 点【课程平台】
  → 这时才下发 course_token
```

`login_capture.py` 打开第一行地址，后面三步由用户在窗口里点。脚本轮询所有域下的 `course_token` 候选，逐个调课程接口校验，**通了才落盘**——不靠 URL 也不靠 cookie 是否存在判断，因为同名过期 cookie 会骗人。

## 五种考核形态，五种写法

同一批逐字稿，写错了形态等于白做。`exams.json` 里的 `assessment` 决定产出：

| 形态 | 考场限制 | 产物重点 |
|---|---|---|
| `exam-close` 闭卷 | 不能带 | 「能默写出来的清单」：公式、位图、时序、手算步骤 |
| `exam-open` 开卷 | 能带 | 「查得到的索引」：按题型排、公式带适用条件、必出 PDF |
| `quiz` 随堂/考察 | 常可带本子 | 课堂提问全清单（包括与专业无关的论文、简历、报告问题） |
| `report` 课程报告 | — | 报告规范 + 提纲模板 + 素材论点映射，单文件交付 |
| `lab` 上机考核 | 常允许 AI | 算法清单 + 代码骨架 + 评分口径 + 答辩问题 |

## 仓库结构

```
SKILL.md                    技能主文件：五阶段流程与分步交互设计
AGENTS.md                   给其它 AI 助手的入口说明（Claude Code、Cursor 等）
references/
  stage1-capture.md         抓取：登录、清单、流水线、音频体检
  stage2-distill.md         提炼：定位口径、并行派子代理、digest 模板
  stage3-authoring.md       成稿：章节骨架、组件、SVG/公式约定、体例红线
  stage4-qa.md              验收：静态/浏览器/打印三关
  exam-formats.md           五种考核形态的差异
  api.md                    平台接口与字段
  troubleshooting.md        常见故障（登录部分排在最前）
scripts/                    抓取 5 个 + 校验导出 5 个 + 工作区生成
assets/                     站点 CSS、页面骨架、入口页模板、本地公式组件
```

`SKILL.md` 是给 AI 的执行指令，人也可以当文档读；带 `AGENTS.md` 是为了让 WorkBuddy 之外的助手（Claude Code、Cursor 等）一进仓库就知道从哪开始。

## 已知边界

- 只实现了湖北大学课程平台的抓取，其他平台需要自己写 `hubu_export.py` 的等价物；整理阶段的约定不变。
- 转写依赖 `faster-whisper`，NVIDIA 显卡下约 40 秒/节；纯 CPU 会慢 5–8 倍。
- 空录制课次（三个机位前 2 分钟都无声音）换源无效，笔记里会写明原因。
- 平台接口随时可能变，`troubleshooting.md` 记录了截至 2026-11 的行为。

## 使用须知

这是给「抓自己已选课程」用的工具，不是爬虫框架：

- 只处理自己账号能看到的课程，不要把账号或 Cookie 分享给别人
- 下载的内容仅供个人复习，不要再分发课程录像或课件
- 抓取频率保持克制（脚本默认已加延迟），不要给学校服务器造成压力
- 各校规定不同，使用前先确认学校对录播下载的要求

## 许可证

代码以 MIT 许可发布，见 `LICENSE`。

随仓库分发的第三方组件（MathJax 构建产物）与运行时依赖清单见 `THIRD-PARTY-NOTICES.md`。
