# AGENTS.md

本仓库是一个 **Agent Skill**，不是给人照着敲的脚本集合。入口是 `SKILL.md`。

## 如果你是 AI 助手

1. **先完整读 `SKILL.md`**。它定义五个阶段、每阶段的验收标准，以及分步交互规则（每轮最多问 4 个问题）。
2. **需要某阶段的细节时再读对应文件**，不要一次全读进来：
   - `references/stage1-capture.md` 登录与抓取
   - `references/stage2-distill.md` 从逐字稿提炼考点
   - `references/stage3-authoring.md` 写稿规范（组件、SVG 约定、体例红线）
   - `references/stage4-qa.md` 校验与导出
   - `references/exam-formats.md` 五种考核形态的差异
3. **不要跳过「问清开卷还是闭卷」**。形态决定写法：闭卷要「能默写的清单」，开卷要「查得到的索引」，随堂考要「课堂提问全清单」，报告课根本不考知识。写错形态等于白做。
4. **登录一律用脚本弹浏览器**，不要让用户按 F12 抄 Cookie。入口是统一认证，不是业务系统自己的登录页。
5. **不要把 `config.json`、`.browser/` 里的任何内容写进输出**，也不要在对话里回显认为凭据。

## 用户最可能的开场白

> 把某门课的录播做成复习资料

按 `SKILL.md` 的「第 0 步」开始：先问平台与学期、要处理哪几门、材料在不在手上。拿到回答再往下走，不要一次性问完所有事情。

## 非 WorkBuddy 环境

`SKILL.md` 是纯 Markdown，任何能读文件的助手都能照着执行。脚本是普通 Python / Node，无框架绑定。

## 改动约定

- 改完 `SKILL.md` 或 `references/` 后，同步更新 `~/.workbuddy/skills/lecture-to-exam-kit/` 下的安装副本（或直接以本仓库为准重新安装）。
- 新增脚本要写清用法到 docstring 顶部，并在对应的 `references/stage*.md` 里留一句索引。
