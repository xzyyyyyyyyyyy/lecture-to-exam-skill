# 阶段一：把课抓下来

目标：本地得到 `out/notes/<课程>/<编号>_<节次>.md`（带时间戳的逐字稿）和 `out/slides/<课程>/<编号>/slide_XXX.jpg`（PPT 抽帧）。
本阶段只做抓取与体检，不做任何整理。全程本地处理，音频不出本机。

## 0. 铺工作目录

脚本按相对路径找 `out/`，必须把脚本和输出放在同一层：

```bash
mkdir -p <crawl_dir> && cd <crawl_dir>
cp $SKILL_DIR/scripts/*.py $SKILL_DIR/scripts/*.bat .
cp $SKILL_DIR/scripts/config.example.json config.json
```

目录最终长这样：

```
<crawl_dir>/
├── hubu_export.py  hubu_pipeline.py  hubu_parallel.py
├── audio_health.py bundle_course.py
├── config.json          # 登录态，等同账号凭证：不进版本库、不外发、不截图
├── out/
│   ├── videos.json          # 课次清单（追加式，勿覆盖）
│   ├── transcripts/<课程>/  # 逐字稿 json/srt/md
│   ├── notes/<课程>/        # 课堂笔记 md（下一步的输入）
│   └── slides/<课程>/       # PPT 抽帧
├── audio/                   # 每节课的 mp3
└── materials/               # 老师发的 PPT/讲义（可选，用来校正术语）
```

依赖：

```bash
pip install numpy onnxruntime faster-whisper pyyaml requests packaging jinja2 imageio-ffmpeg
pip install nvidia-cublas-cu12 nvidia-cudnn-cu12   # 有 NVIDIA 显卡才装
export HF_ENDPOINT=https://hf-mirror.com           # 国内拉模型走镜像
```

首次运行会下 Whisper 模型：small 约 500 MB，medium 约 1.5 GB。

## 1. 拿到登录态

优先用脚本自动抓：**替用户弹出浏览器窗口，用户只负责走登录流程，脚本在旁边等着取 Cookie**。人手把手教 F12 是最容易卡住的一步，能省则省。

### 1.0 先搞清楚入口在哪（踩过的坑）

**不要**直接打开 `https://zhjs.hubu.edu.cn:6440/coursePlatform/#/login`——那个页面上没有可用的账号入口，登进去拿不到 `course_token`。同一个域名的 443 端口更只是个 nginx 默认页。

真实链路是三级跳：

```
sso.hubu.edu.cn/lyuapServer/login?service=https://one.hubu.edu.cn/shiro-cas
   ↓ 登录（学号/密码，或切「账号登录」，或微信扫码）
one.hubu.edu.cn（智慧情缘 / 一网通办）
   ↓ 点【智慧教育平台】
   ↓ 再点【课程平台】
zhjs.hubu.edu.cn:6440/coursePlatform/#/courseCenter/index
   ↓ 到这里浏览器里才有 course_token
```

脚本打开的就是第一行的统一认证地址，后面三步由用户在窗口里点。

### 1.1 自动抓（推荐）

```bash
python login_capture.py --workdir <crawl_dir>
```

脚本做的事：

1. 用 Playwright 起一个**真实可见**的 Chromium 窗口，打开统一认证登录页（`sso.hubu.edu.cn/lyuapServer/login?service=…`）
2. 在终端打印三步指引，用户登录后依次点【智慧教育平台】→【课程平台】
3. 轮询 `ctx.cookies()` 里所有名为 `course_token` 的候选（不同域可能同名），逐个拿去调 `/cp/course/getTimeList` 验证
4. 任一个验证通过 → 写 `config.json` → 关掉窗口；不通过就继续等下一个候选
5. 按当前页面打印进度（统一认证页 / 智慧情缘 / 课程平台），每约 14 秒补一行等待状态
6. 用户中途点开的新标签会打 `[新标签] <url>`（点【课程平台】常是新窗口）
7. 超时 → 截图存 `<crawl_dir>/login_fail.png`，据此判断卡在哪一级

给用户的说明只要这几句：

> 会弹出一个浏览器窗口，你先登录统一身份认证，然后进「智慧情缘」点【智慧教育平台】，再点【课程平台】，到能看到「我的课程」的页面就行，窗口会自动关掉。

账号密码由用户自己敲，脚本不接触、不保存——这一点要讲明，否则用户会怀疑。

浏览器用独立的 user-data-dir（`<crawl_dir>/.browser`），SSO 会话会记住。**下次再跑通常只需点两下入口**；要强制重登加 `--relogin`。

| 参数 | 用途 |
|---|---|
| `--workdir` | config.json 与浏览器 profile 放哪 |
| `--timeout 600` | 等登录的秒数，默认 600（实测走完三级跳约 80 秒） |
| `--relogin` | 清掉旧 Cookie 强制重新登录 |
| `--selftest` | 注入假 token，只验证「检测 → 写盘 → 校验」链路 |

依赖：`pip install playwright && python -m playwright install chromium`。

**判断"登录成功"以接口校验为准，不看 URL**：URL 到了 `one.hubu.edu.cn` 只说明认证过了，`course_token` 要到课程平台才下发；而不同域下可能有同名的过期 token。所以脚本是「收集所有候选 → 逐个试接口 → 通了才落盘」。有的系统把 token 放 localStorage，也可以两处都读。


### 1.2 手工兜底（自动失败时）

平台要求请求里**同时**带 `course_token` 和 `JSESSIONID`，缺一个就返回「您暂未登录」。

让用户：

1. 用 Chrome / Edge 打开 `https://zhjs.hubu.edu.cn:6440/coursePlatform/`，**正常登录**。
2. 按 `F12`，切到 **Network（网络）** 面板。
3. 过滤框输入 `cp/`。
4. **刷新页面**，列表里会出现若干 `cp/...` 请求。
5. 点任意一条 → **Headers（标头）** → **Request Headers（请求标头）** → 找到 `Cookie:` 整行复制。
6. 粘贴给助手，或写进 `config.json`。

`config.json` 两种写法都行：

```json
{"cookie": "JSESSIONID=AAAA...; course_token=bbbb...; sidebarStatus=1"}
```

```json
{"course_token": "bbbb...", "cookie": "JSESSIONID=AAAA...; course_token=bbbb...; sidebarStatus=1"}
```

`load_token()` 会从整行 Cookie 里自动提取 `course_token`，所以只贴一整行最省事。

**不要**把 Cookie 写进命令行参数（`--token` 会留在 shell 历史里），只写 `config.json`。

### 1.3 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 窗口弹了但一直是登录页 | 用户还没登录 / 窗口被挡在后面 | 看状态日志里的「页面」与截图；把窗口切到前台再输 |
| 返回「您暂未登录」 | Cookie 不全或已过期 | 重跑 `login_capture.py --relogin` |
| 只拿到 `JSESSIONID` | 登录没走完（还停在验证码） | 重新登录走完整流程 |
| 自动抓一直失败 | 平台改版 / SPA 换了存 token 的位置 | 退回 1.2 手工复制，并把现象记到 troubleshooting |
| 想确认脚本本身有没有问题 | — | `python login_capture.py --selftest`：注入假 token，验证「检测 → 写盘 → 接口校验」链路；预期看到 `[555] 您暂未登录`，说明校验生效 |


## 2. 确定学期与课程

先拉课程清单，让用户在清单里勾选本次要处理哪些课：

```bash
python hubu_export.py courses        # 打印全部课程及 rpId
```

把返回的课程名原样列给用户确认。**只处理用户勾选的课**：后面所有命令都靠 `--course` 过滤，
不勾的课不要跑，否则会白等几十分钟转写。

同时问清三件事（`assets/exams.example.json` 里对应字段）：

- 每门课的**考核形态**：开卷 / 闭卷 / 随堂测验 / 课程报告 / 上机考核
- 考试**日期**（没有就留 `null`，入口页会排到最后并标「待定」）
- 老师给的**范围边界**（哪几章不考、能不能带资料）

这三项决定了后面整理阶段的详略与产出形式，见 `references/exam-formats.md`。

## 3. 拉课次清单

```bash
python hubu_export.py videos --append --dry-run   # 先看平台新增了哪几节
python hubu_export.py videos --append             # 确认无误再追加
```

**必须带 `--append`**。平台按课程分组返回，新录播插在每组前面；直接覆盖 `videos.json` 会让历史笔记的文件名与编号整体错位，之前做好的链接全部失效。
追加后新课次从「现有条数 + 1」开始编号，并另存一份 `out/videos_latest.json` 便于比对。

## 4. 跑流水线

```bash
python hubu_parallel.py --all --prep 3 --asr 2
```

单节耗时参考：下载 128 MB 约 25 秒、全片抽帧约 24 秒、GPU 转写 60–110 秒；3 准备 + 2 转写约 40 秒/节。

| 参数 | 用途 |
|---|---|
| `--course 通信原理` | 只跑某门课，可重复传 |
| `--rp <rpId,...>` | 只跑指定课次，用于增量补抓 |
| `--model small/medium` | medium 术语准确率明显更高，速度约为 small 的 1/5；涉及大量公式与专业名词时值得等 |
| `--force-asr` | 忽略已有逐字稿重转（换模型时用） |
| `--defer "工程伦理,工程项目管理"` | 排到队尾 |
| `--skip-deferred` / `--only-deferred` | 分两批跑，先把要考的课做完 |
| `--no-batched` | 显存紧张时回退串行 |

断点续传：已完成课次记在 `out/pipeline_state.json`，中断后重跑自动跳过，音频与 PPT 直接复用。

**并行跑多门课时**：`--prep 3 --asr 2` 是单卡的安全值；显存 < 8 GB 用 `--asr 1`；纯 CPU 转写会把预计时间放大 5–8 倍，先只跑一门验证。

## 5. 音频体检

```bash
python audio_health.py audit
```

输出 `out/音频体检报告.md`。判定：RMS < 0.003、近静音 > 97%、或每分钟字数 < 20 视为无声。

两类要分清：

- **空录制**：三个机位前 2 分钟预检 RMS 都 < 0.001，属停课或录播没拾音。换源无效，笔记里写明原因即可。
- **音量偏低**：RMS 0.01–0.03、字数偏少，通常是课上讲得少或在放视频，不是没声音。

确需换源：

```bash
python audio_health.py refill --camera 老师
```

## 6. 验收（不过不进入整理阶段）

- `out/videos.json` 条数 = `pipeline_state.json` 的 done 数，`out/pipeline_failed.json` 为空
- 每节课都有 `.md`、`.json`、`.srt`、`.mp3`、`timeline.json`
- `out/index.md` 里的笔记链接全部可达
- 空录制课次的笔记含「没有可用声音」字样，逐字稿为 `[]`
- 逐字稿里出现的高频错词（人名、型号、专业术语）在黑名单里记下来，整理阶段要统一替换

验收通过后再进 `references/stage2-distill.md`。
