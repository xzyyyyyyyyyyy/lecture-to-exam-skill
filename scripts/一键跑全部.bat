@echo off
chcp 65001 >nul
cd /d "%~dp0"
set HF_ENDPOINT=https://hf-mirror.com
echo ============================================================
echo  课程录播 - 声音 + PPT + 逐字稿 批量生成（并行加速版）
echo  默认：课件机位单文件 + 3 路准备 / 2 路 GPU 转写并发
echo  静音课会自动预检老师/学生机位换源，确认为空录制则写明原因
echo  顺序：先跑主干课，最后跑 工程项目管理 / 工程伦理 / 习近平新时代中国特色社会主义
echo  可选参数示例： 一键跑全部.bat --audio-camera 老师
echo                一键跑全部.bat --course 通信原理
echo                一键跑全部.bat --prep 3 --asr 2
echo                一键跑全部.bat --skip-deferred  ^(只跑主干课，延后课另跑^)
echo                一键跑全部.bat --only-deferred  ^(补跑延后课^)
echo                一键跑全部.bat --no-defer       ^(恢复原始顺序^)
echo                一键跑全部.bat --no-batched    ^(质量优先^)
echo  中断后直接重新运行即可断点续传
echo ============================================================
python hubu_parallel.py --all --prep 3 --asr 2 %*
echo.
echo ============================================================
echo  正在做音频体检：检查每节课的声音是否真的有效
echo ============================================================
python audio_health.py audit
echo.
echo  报告：out\音频体检报告.md
echo  若列出"需要换源"的课，运行下面这行自动改用老师机位重做：
echo      python audio_health.py refill --camera 老师
echo ============================================================
echo 处理结束。结果在 out\notes\ 和 out\index.md
pause
