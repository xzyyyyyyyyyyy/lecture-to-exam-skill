# 常见故障

## 0. 登录这条路走不通（先看这条）

**症状 A**：打开 `zhjs.hubu.edu.cn` 只看到 `Welcome to nginx for Windows!`。
→ 443 端口不是课程平台，课程平台在 **6440**。

**症状 B**：`https://zhjs.hubu.edu.cn:6440/coursePlatform/#/login` 能显示登录框，但登录后仍然拿不到可用的 `course_token`，接口一直返回 `[555] 您暂未登录`。
→ 这是**平台自己的登录页，不能用**。账号是在统一身份认证上认证的，必须走这条三级跳：

```
sso.hubu.edu.cn/lyuapServer/login?service=https://one.hubu.edu.cn/shiro-cas
  → 登录后回到 one.hubu.edu.cn（智慧情缘）
  → 点【智慧教育平台】
  → 点【课程平台】（常在新标签打开）
  → 到这一步浏览器里才会下发 course_token
```

`login_capture.py` 打开的就是第一行地址，后面三步由用户在窗口里点。

**症状 C**：脚本等了很久，日志一直停在「统一身份认证页」。
→ 用户没登录，或窗口被挡在后面。切到前台，注意 SSO 页默认是**微信扫码**，要输学号密码得先点「账号登录」。

**症状 D**：日志显示到了「智慧情缘」但一直没后文。
→ 用户没点那两下。提醒他点【智慧教育平台】→【课程平台】。

**症状 E**：拿到 `course_token` 但接口返回 `[555]`。
→ 大概率抓到了别的域下的同名过期 token。脚本会自动继续试下一个候选；手工处理时确认 token 来自 `zhjs.hubu.edu.cn` 域。

## 1. 接口返回 `[555] 您暂未登录`

`course_token` 过期，或 Cookie 里缺 `JSESSIONID`。重跑 `python login_capture.py --relogin` 重新取一次即可。只贴一整行 Cookie 也能用，`load_token()` 会自动提取 `course_token`。

## 2. 准备完成但零转写，日志里有 traceback

大概率是 Python 被升级后依赖丢失。表现很迷惑：准备线程还在下载、抽帧，看起来"只是慢"，实际转写线程已经崩了。

```bash
python -c "import numpy, onnxruntime, faster_whisper, yaml"
pip install numpy onnxruntime pyyaml requests packaging jinja2
```

先看日志里的 `ModuleNotFoundError` 再补包，别盲目重装。

## 3. 单节转写 10 分钟以上

显存被别的程序吃满，CTranslate2 退到共享内存。查显存：

```bash
nvidia-smi --query-gpu=utilization.gpu,memory.used,memory.total --format=csv,noheader
```

8GB 卡上超过 7GB 就会这样。降到单实例：

```bash
python hubu_parallel.py --all --asr 1 --batch-size 4
```

或关掉占显存的程序（游戏、浏览器硬件加速）。

## 4. CUDA 报缺 DLL

```bash
pip install nvidia-cublas-cu12 nvidia-cudnn-cu12
```

`hubu_pipeline.setup_cuda_dlls()` 会把 site-packages 里的 `nvidia/*/bin` 加进 PATH，Windows 上必须调用它，否则 `cublas64_12.dll` 找不到。

## 5. 下载很慢或停住

单节 128MB 正常 25~40 秒。判断是否在推进：

```bash
ls -l _tmp/_par*.mp4    # 隔几秒看大小是否增长
```

3 路准备已足够，再加线程不会更快（服务器端限速）。

## 6. 中断后重跑出问题

- 清空槽位标记，避免复用被 kill 时写了一半的 mp4：`_tmp/_par*.mp4.tag` 写成空字符串即可（不删文件）。
- `timeline.json` 和逐字稿 `.json` 都有可解析校验，半截文件会自动重抽/重转，无需手工清理。

## 7. 判定为空录制

三个机位前 2 分钟预检 RMS < 0.001，说明整段没有拾音（停课、调课或录播设备没开麦）。换源救不回来。这类课会写进 `out/empty_lectures.json`，并生成一份说明笔记，不产出假逐字稿。

## 8. PPT 页数异常多（超过 150 页）

课件里嵌了视频或动画，画面差异去重失效，几乎每帧都判成新页。不影响逐字稿，只让笔记图片变多。需要干净版时提高阈值重抽：

```bash
python hubu_parallel.py --course <课程> --slide-threshold 12 --force
```

## 9. 专业术语识别错误

small 模型对术语很差（段基址→断击指、译码→异码、控制字 91H→A1H）。用 medium 重转该课程：

```bash
python hubu_parallel.py --course 微机原理与应用 --force-asr --model medium --asr 2
```

medium 单节约 200~500 秒。也可以先在 `hubu_pipeline.hotwords_for()` 里补该课程的术语表，再重转。

## 10. 磁盘占用过大

每节 mp3 约 17MB、PPT 图 30~100MB。全量 200 节约 6~8GB。打包时用 `--no-audio` 可省约 90%。

临时文件 `_tmp/`、`videos/`（`--keep-video` 保留的原片）、`_probe_*.mp4` 可以清，但项目默认零删除，清理前确认不再需要断点复用。
