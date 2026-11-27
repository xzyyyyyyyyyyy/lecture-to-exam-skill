# 第三方组件声明

本仓库的代码以 MIT 许可发布（见 `LICENSE`）。随仓库分发的第三方组件如下，其许可与本项目不同。

## assets/site/vendor/tex-svg.js

- **项目**：MathJax
- **项目主页**：https://www.mathjax.org/
- **许可**：Apache License 2.0
- **说明**：该文件是 MathJax 的 SVG 输出构建产物，用于页面离线渲染 LaTeX 公式。为满足「双击即可打开、无需联网」的使用场景，直接内置于仓库，未作修改。
- **许可全文**：https://www.apache.org/licenses/LICENSE-2.0

## 运行时依赖（未随仓库分发）

| 组件 | 许可 | 用途 |
|---|---|---|
| [Playwright](https://playwright.dev/) | Apache License 2.0 | 弹出浏览器取登录态、页面校验与 PDF 导出 |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | MIT | 本地语音转写 |
| [onnxruntime](https://onnxruntime.ai/) | MIT | 推理后端 |
| [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg) | BSD-2-Clause | 视频解码与抽帧 |
| [PyYAML](https://pyyaml.org/) | MIT | 配置读取 |
| [Jinja2](https://palletsprojects.com/p/jinja/) | BSD-3-Clause | 模板渲染 |

这些依赖由使用者通过 `pip install -r scripts/requirements.txt` 自行安装。

## assets/site/style.css 与页面模板

本项目原创，随 MIT 许可发布。
