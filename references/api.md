# 平台接口与鉴权

## 基础约定

- 站点：`https://zhjs.hubu.edu.cn:6440`
- 接口前缀：`/cp`（不是前端 JS 里写的 `/prod-api`）
- 方法：POST，请求体 JSON，`Content-Type: application/json;charset=UTF-8`
- 鉴权：请求头 `X-Token` = `course_token`；同时 Cookie 必须带 `JSESSIONID`，两者缺一都会返回 `[555] 您暂未登录`
- 加密：`config.json` 中 `encryption_config.enabled=false`，请求体明文，无需额外加密

## 关键接口

| 接口 | 入参 | 说明 |
|---|---|---|
| `/cp/course/getTimeList` | 空 | 学期列表，取 `xqCode` |
| `/cp/course/getCourseList` | `{xqCode, searchName}` | 课程列表 |
| `/cp/courseInfo/ResourceList` | `{courseCode, fz_id, beginTime, endTime, xqCode, page, pageSize}` | 某门课的录播列表，`pageSize` 给 9999 一次取完 |
| `/cp/courseInfo/video/getVideoDownloadUrl` | `{id: rpId, userId}` | 返回老师/学生/课件三个机位的直链 |
| `/cp/courseInfo/getCourseSchedDetail` | `{courseSchedId, resId, rpLookType:"1"}` | 返回 `streamMap`，含 `teaStreamHlsUrl`、`stuStreamHlsUrl`、`vgaStreamHlsUrl` |
| `/cp/courseInfo/getSubtitleFile` | `{rpId, type:"vtt"}` | 平台字幕；实际全部为「未转写」，不可依赖 |
| `/cp/courseInfo/video/subtitleStatusByRpId` | `{rpId}` | 字幕状态查询 |
| `/cp/courseInfo/video/transferSubtitleByRpId` | `{rpId}` | 提交云端转写任务，队列长期无产出，不要作为主路径 |
| `/cp/courseInfo/video/queryHandoutByInfoId` | `{id: rpId, userId: token}` | 实时讲义 |
| `/cp/courseInfo/video/queryCourseVideoZsdList` | `{rpId}` | 知识点时间点，通常为空 |
| `/cp/courseInfo/video/queryCourseVideoCutList` | `{rpId}` | AI 片段，通常为空 |

## 录播字段

| 字段 | 含义 |
|---|---|
| `rpId` | 录播唯一 ID，断点和增量都靠它 |
| `rpName` | 课次时间串，如 `2026-11-05 14:55-15:40`，笔记文件名由它生成 |
| `date_time` | 上课日期 |
| `courseSchedId` | 课表 ID，查 streamMap 时用 |
| `teacherName` | 教师 |
| `rpSize` | 文件大小（MB） |

脚本会在每条记录上注入 `_course`、`_course_num`、`_fz_id`、`_xq_code`，后续筛选和命名都依赖这些字段。

## 机位

| 机位 | 体积（49 分钟） | 内容 | 适用 |
|---|---|---|---|
| 课件 | 约 128MB | 屏幕画面 + 音频轨 | 默认。一个文件同时用于抽 PPT 和提音频 |
| 老师 | 约 721MB | 教师机位 | 课件机位静音时换源，或需要教师板书时 |
| 学生 | 约 128MB | 教室全景 | 备用 |

## 已知陷阱

- **下载服务器忽略 `Range` 头**，一律返回 200 全量流。做前 80MB 音量预检时必须 `resp.read(80*1024*1024)` 后立刻 `close()`，否则会把整个文件拉下来。
- **平台字幕不可用**：状态全为「未转写」，`transferSubtitleByRpId` 提交后长期无产出，不要等它。
- **列表顺序是倒序**：课程组内新课次排在前面，直接覆盖清单会让历史编号整体后移，必须用 `--append`。
