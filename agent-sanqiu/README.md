# 三秋 1.0.0

照 Hermes Desktop 的壳做的自家桌面 agent：Electron 无边框窗口 + 网页界面（`index.html`/`app.css`/`app.js`）+ Python 标准库工具层（`server.py`）。
参考 `sanqiu-exe-v12.zip` 的意图（贾维斯 + 毛玻璃 + 设置里填接口/模型/Key），按 Hermes 桌面端的布局和质感重做，并且核心链路已经实测跑通。

## 用法

环境要求：Node.js 18+（仅运行/打包时需要）、Python 3.10+（运行时必需）、Ollama + `jarvis-brain` 模型（用本地模型时需要）。

1. 首次准备（在本目录执行一次）：
   ```bash
   npm install
   ```
2. 启动：
   - 双击 `诊断启动.bat`（会先自检 Node / Python / electron，再启动并打印日志）
   - 或命令行 `npm start`
3. 打包成单文件 EXE（可选）：
   - 双击 `打包EXE.bat`，或 `npm run dist`，产物 `dist\三秋-1.0.0.exe`（约 75 MB，未随仓库提交）
   - 打包后的 EXE 双击即用，不需要装 Node；本机仍需有可用的 Python 3（3.10+）
   - 已发布版本：[Releases v1.0.0](https://github.com/qq996741212/jarvis-brain/releases/tag/v1.0.0) 的 `sanqiu-1.0.0-win-x64.exe`

模型：默认走本机 Ollama 的 `jarvis-brain`（`http://127.0.0.1:11434/v1`，Key 留空即可）。没装本地模型时，点左下角「设置」换别的 OpenAI 兼容服务商，或在 `config.json` 里填 base / model / key。

**装本地模型（公开版 GGUF）**：

```bash
python fetch_model.py        # 或双击「拉取本地模型.bat」
```

<!-- MODEL-BLOCK:START -->
会从 [Release model-v16](https://github.com/qq996741212/jarvis-brain/releases/tag/model-v16) 下载 `jarvis-brain-v16-q3.gguf`（约 2.08 GB），校验 sha256，再 `ollama create jarvis-brain -f Modelfile`。最新两版（v17、v18）仅作者自用，不公开；以后每出新版就自动公开 v(n-2)。当前公开版由 [`models.json`](../models.json) 指定。手动装：把 gguf 和 `Modelfile-v16` 放同目录，`ollama create jarvis-brain -f Modelfile-v16`。
<!-- MODEL-BLOCK:END -->

## 界面（对照 Hermes Desktop）

- 标题栏：三秋 logo、当前会话名、命令面板（Ctrl+K）、深浅色切换、最小化/最大化/关闭
- 最左图标轨：对话 / 智能体 / 例行 / 资源库 / 记忆 / 设置
- 会话侧栏：新对话（Ctrl+N）、搜索、按今天/昨天/最近 7 天分组的会话列表、底部「工具层在线」状态和版本号
- 对话区：用户气泡、贾维斯头像、工具卡片（可展开看输出）、流式打字、代码块/标题/列表的 Markdown 渲染、危险操作确认卡片
- 输入框：Enter 发送 / Shift+Enter 换行 / 自动长高，`/new` `/clear` `/model` `/theme` `/memory` `/settings` `/help`
- 设置弹层（Ctrl+,）：模型（服务商预设、Base URL、模型、Key、测试连接）、语音（**贾维斯的音量 / 我的音量** 两个滑块，写进 `jarvis-skydive/config.json` 的 `speaker_volume` / `mic_level`，贾维斯每秒巡盘、1 秒内生效，`GET/POST /api/voice`）、外观（深色/浅色/跟随系统）、关于（版本、数据目录、日志路径）
- 模型下拉：点右上角模型胶囊快速切换预设
- 面板页：智能体（工具清单、系统提示）、记忆（memory.md 原文）、资源库（技能、工具说明、数据目录）

## 对话长度 / 上限说明

- 三秋 本身不限输入长度：输入框无 maxlength，历史整段发给模型；只保留最近 60 个会话。
- 工具输出有截断：`run_cmd` 留最后 4000 字、`read_file` / `web_fetch` 前 8000 字、`list_window` 2000 字；喂给模型的长期记忆前 4000 字、每个技能前 2000 字。
- 真正的限制在本地模型：jarvis-brain 的 Modelfile `num_predict 140`（回复最多约 140 token）；Ollama 运行时 context 4096（模型本身支持 40960），实测约 1.8 万字上下文时模型答不出来。
- 小模型不会返回结构化 `tool_calls`，会把调用写成 `<tool_call>{"name":..,"arguments":{..}}</tool_call>` 文本（还可能把同一调用重复吐 4 次）。`server.py` 做了兜底：流式时扣住这段 XML，结束时解析成 tool_calls；同参数调用去重；全是重复调用时直接收尾；执行完工具再问模型时发 `delta_reset` 让前端清掉上一段文字。

## 本地模型（jarvis-brain）

默认配置已切回本机 Ollama 的蒸馏模型：`base = http://127.0.0.1:11434/v1`，`model = jarvis-brain`（Key 留空也可以，本机地址放行）。设置里的预设带 `贾维斯本地 brain` / `贾维斯本地 brain v2` 两个（v2 现在与 jarvis-brain 同一个模型）。

本地分支（`server.py`）现在这样调模型，也配套修了 jarvis-brain 本身（仓库根目录的 `README.md` 有训练细节）：

- **走原生 `POST /api/chat` + `think: false`**：关掉 Qwen3 思考通道，回复直接进 `content`，不会再出现「整段话在 reasoning 里、content 为空」或把「好的，用户让我…」这种自我分析泄进正文。
- **不传 `tools`，改用 system 末尾的【可用工具】文本协议**（`tool_protocol_text()`，与 jarvis-brain 训练数据同一份文字）：模型自己写 `<tool_call>\n{"name": ..., "arguments": {...}}\n</tool_call>`。流式时 `_TextFilter` 把这段扣住不给前端看，`_finalize_msg` 再解析成 tool_calls 执行；`SANQIU_OLLAMA_TOOLS=1` 可切回结构化 tools 传参。
- **工具调用能力来自 LoRA 续训**：jarvis-brain 用 `scripts/gen_tool_data.py` 生成的 218 条工具对话 + 218 条「先闲聊再要工具」的多轮样本续训过，问「运行命令 echo hi 并告诉我输出 / 看看桌面有什么文件 / 截个屏 / 记住… / 现在几点」都会真的调工具。
- **稳定化兜底**：同参数调用去重（模型常一口气重复 4 次）、重复时不再多画工具卡片、连续两轮重复就收尾；`_collapse_repeat` 折叠模型重复两遍的同一句话；`_resolve_path` 兜住 `Desktop` / `桌面` / `\\Users\\li\\Desktop` 这类写法；危险命令照常调用工具、由服务端弹确认。
- Ollama 需在跑（`ollama serve`，默认 127.0.0.1:11434）。
- 效果：全新会话里「运行命令 echo hi 并告诉我输出」→ `run_cmd{"cmd":"echo hi"}` → 「先生，命令已经执行，输出是 hi。」；闲聊「你好，你是谁」不会乱调工具。1.7B 小模型偶尔仍会措辞不稳（如 `time` 忘了带 `/t`），复杂任务可临时切 DeepSeek。

## 文字发糊的处理（本机实测）

部分新 NVIDIA 驱动下 Chromium 报 `bgra8OverlaySupport = SOFTWARE`：走硬件合成时窗口文字丢了亚像素渲染、被二次采样发糊。修法是 `main.js` 里默认 `app.disableHardwareAcceleration()`（renderer 进程带 `--disable-gpu`），需要对比时可 `SANQIU_GPU=1` 临时开回硬件加速。

- 窗口用不透明（`transparent:false`，底色跟主题），透明分层窗口在 Windows 上也会让文字发虚；`SANQIU_OPAQUE=0` 可切回透明。
- 主题偏好存 `config.json` 的 `theme` 字段（端口每次启动都变，localStorage 的 origin 跟着变存不住）。
- 验证方法：CDP `Page.captureScreenshot` 取渲染器像素，与 `ImageGrab` 截屏逐像素比。修前屏摄 vs 渲染器均差 0.59、边缘能量 4.51 vs 4.69；修后两者完全一致（均差 0.0、4.69）。

## 和 v12 的差异（都是实际踩到的坑）

| 问题 | v12 | 本版 |
| --- | --- | --- |
| 窗口 | `transparent:true` 但没关系统边框，Windows 上并不透明；没有窗口按钮 | `frame:false` 自绘标题栏 + 最小化/最大化/关闭，深色藏青配色沿用 Hermes 的 portal 色板 |
| 打包后找不到 server.py | 打进 asar，Python 读不到 asar | `asar:false`，并把 `icon.ico` 补进 files（v12 漏了会打包失败） |
| 找 Python | 只认 Python312/311，本机 3.14 就报错 | 依次试 `SANQIU_PYTHON`、`python`、`py -3`、3.14~3.10、`Local\Programs\Python\Python3*`、Hermes 自带 python |
| 端口 | 写死 18770，被占就白屏 | 每次启动挑空闲端口，等 `/api/ping` 通了才加载页面 |
| 数据位置 | 写在程序目录，portable 每次运行解压到临时目录，配置会话每次都丢 | 统一存 `%APPDATA%\Sanqiu` |
| 工具依赖 | 需要 pip 装 pillow + uiautomation | 纯标准库 + 系统 PowerShell（截屏 System.Drawing，控件 UIAutomation），另加 `list_dir` |
| 文字清晰度 | 透明窗口 + 硬件合成，文字发糊 | 不透明窗口 + 软件渲染（`disableHardwareAcceleration`），屏摄与渲染器像素完全一致 |
| 对话 | 一次性 JSON，没流式 | SSE 流式 delta + 工具事件分开推，前端边流边渲染工具卡片 |
| 危险操作确认 | 整轮重发，可能重复执行前面的工具 | 服务端断点暂存（PENDING），确认后从那一条接着跑，不重复调模型、不重复执行 |
| 编码 | 直接 utf-8 解码 cmd 输出，中文乱码 | utf-8 / gb18030 逐个试 |
| 会话 | 不刷新、切不回去 | 新建/切换/删除/搜索/Ctrl+N，自动保存 |
| 启动失败 | 白屏没提示 | 错误页 + 日志路径；日志在 `%APPDATA%\Sanqiu\sanqiu.log` |

## 数据位置

`%APPDATA%\Sanqiu\`

- `config.json` 接口、模型、Key（只在本机，明文）
- `sessions.json` 会话
- `memory.md` 长期记忆（贾维斯 `remember` 工具追加）
- `sanqiu.log` 启动日志

## 工具

**操作层（21 个）**：`run_cmd`、`read_file`、`write_file`、`list_dir`、`find_files`、`file_op`、`delete_file`、`archive`、`clipboard`、`web_fetch`、`remember`、`memo`、`git_op`、`log_tail`、`env_check`、`sys_status`、`proc`、`net`、`launch`、`batch_convert`、`alias`

**眼睛与手（8 个）**：`screenshot`、`screen_ocr`、`list_window`、`click_text`、`type_text`、`hotkey`、`window`、`fill_csv_links`

**本地秒答（不走大模型）**：`_fast_intent()` 在 agent_turn 入口直接拦：别名教学/触发（「以后我说开工就是打开记事本」→ `alias teach`；喊「开工」→ `launch 记事本`）、时间日期、`打开X`、`删掉X`（带确认）、`看看屏幕上有什么`、`当前窗口有什么按钮`、`桌面有什么文件`、批量转 webp 清单、查 Python/Node 版本、最占内存、系统状态。0.1–0.3 秒出结果。

**安全规矩落地**：删除不真删，移到 `%APPDATA%\Sanqiu\.trash\<时间>\`（可恢复）；`batch_convert`/`file_op` 批量或覆盖前先给清单确认，`file_op` 中途失败会把已做的搬回去；`window close`/`proc kill`/`git commit` 都走确认卡片；截图另存 `shots/` 只留最近 20 张；别名、待办、剪贴板历史都存本机 DATA 目录。

- `fill_csv_links(links_file, csv_file, column="image_link")`：把 xlsx/csv/txt 里的 http(s) 链接逐条填进目标 csv —— 按第一行数据做模板补行、`id` 列接着现有最大编号往下排、已有链接跳过、改前自动备份 `.bak-时间戳`、写回 UTF-8(BOM)。文件名写错一点（如「QQ5表格.csv」）会在同目录/桌面按名字片段（QQ5）模糊匹配到真文件。实测：「桌面里的图片链接exel表格里的数据，粘贴到QQ5表格里去」→ `fill_csv_links` → 6 行补到 118 行、118 条唯一链接，再问一次直接回「已经有了，不用再填」

- 危险命令（del/rm/format/shutdown/reg delete…）和覆盖已有文件会先弹确认卡片
- `screen_ocr`：**看屏幕**。截全屏 PNG → 放大 2 倍（上限 4200px）→ 本机 Windows OCR（`Windows.Media.Ocr`，zh-CN）→ 返回带原始屏幕坐标的行文本（`x|y|内容`，按 y/x 排序，最多 70 行）。整次约 6 秒（截屏 2.4 s + OCR 3.7 s）。
  - 依赖系统 OCR 语言包：已装 `Language.OCR~~~zh-CN~0.0.1.0`（管理员：`Add-WindowsCapability -Online -Name Language.OCR~~~zh-CN~0.0.1.0`，无需重启）。
  - 实测：1.7B 收到「读一下当前屏幕的文字」会直接调 `screen_ocr` 并照读内容；Electron/Chromium 窗口读不到 UIA 控件树时这是兜底（`list_window`/`click_text` 抓不到）。
  - 准确度：Win OCR 对小号中文常有错字（「文件」→「文亻牛」、「批量」→「批是」），URL/数字/英文基本对；放大到 2–3 倍提升明显，再大（>3×）无收益。
  - 对比过 RapidOCR（PaddleOCR ONNX，pip 292 MB）：准很多但一张 6.7–11 s 且要自带 Python 环境，没采用。
- `list_window` / `click_text` 走 UIAutomation；Chromium/Electron 类应用（包括 Hermes 和三秋自己）默认不向 UIA 暴露控件树，读不到时返回「没读到可点击控件」，这是真实现象，不是报错

## 后端接口（server.py，只监听 127.0.0.1）

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| GET | `/api/ping` | 存活探针 |
| GET | `/api/state` | 配置、会话、技能、记忆、工具清单 |
| GET | `/api/models` | 本机 Ollama 已装模型清单（模型菜单按它列出本地 jarvis 各版本） |
| POST | `/api/config` | 保存 base/model/key（key 留空不改） |
| POST | `/api/test` | 测试模型连通性 |
| POST | `/api/sessions` | 保存会话 |
| POST | `/api/chat` | 一轮对话，SSE：`delta` / `tool` / `tool_result` / `confirm` / `done` / `error` |
