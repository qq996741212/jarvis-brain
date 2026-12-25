# Jarvis Brain

本地大语言模型仓库 + 随模型配套的桌面 AGENT（三秋）。

```
jarvis-brain/
├── README.md            本文件
├── AGENT_CONFIG.md      AGENT 配置与数据位置说明
├── NOTICE.md            许可说明
├── models/              本地模型文件目录（大文件，不进 git）
└── agent-sanqiu/        专属桌面 AGENT「三秋」（Electron 壳 + Python 工具层）
```

## 一、桌面 AGENT（三秋）——下载后直接可用

目录：`agent-sanqiu/`，详细说明见 [`agent-sanqiu/README.md`](agent-sanqiu/README.md)。

**免安装版本（下载即用）**

到 [Releases · v1.0.0](https://github.com/qq996741212/jarvis-brain/releases/tag/v1.0.0) 下载 `sanqiu-1.0.0-win-x64.exe`（约 75 MB 单文件，双击即用，不需要 Node），只需本机有 Python 3.10+；用本地模型时再把 Ollama 和 `jarvis-brain` 模型准备好。校验值见同页 `.sha256` 文件。

**环境要求**

| 组件 | 说明 |
| --- | --- |
| Python 3.10+ | 运行时必需，只用标准库，无需 pip 安装 |
| Node.js 18+ | 只在源码运行 / 打包时需要；用打好的 EXE 则不需要 |
| Ollama + `jarvis-brain` 模型 | 走本地模型时需要；不装也可以，在设置里换成别的 OpenAI 兼容接口 |

**三步跑起来**

```bash
cd agent-sanqiu
npm install      # 首次一次
npm start        # 或双击「诊断启动.bat」
```

启动后默认连本机 Ollama：`base = http://127.0.0.1:11434/v1`、`model = jarvis-brain`，本机地址不用填 Key。
没装本地模型时，点左下角「设置」换服务商，或直接改 `%APPDATA%\Sanqiu\config.json`。

**能做什么**：对话（流式 + Markdown）、调用本机工具（`run_cmd` / `read_file` / `write_file` / `list_dir` / `web_fetch` / `remember` / `screenshot` / `list_window` / `click_text`）、危险操作先弹确认卡片、会话历史、长期记忆、技能文件；深/浅色主题、命令面板、附件。

**打包单文件 EXE**（可选）：`npm run dist` 或双击「打包EXE.bat」，产物 `agent-sanqiu/dist/三秋-1.0.0.exe`（约 75 MB，不随仓库提交）。

**本机数据**（不会进仓库）：`%APPDATA%\Sanqiu\` —— `config.json`（接口/模型/Key）、`sessions.json`、`memory.md`、`sanqiu.log`。

## 二、本地模型

仓库不含模型权重（太大，见 [NOTICE.md](NOTICE.md)）。用 Ollama 拉取或自行训练：

```bash
ollama pull <你的模型名>          # 或从网盘/HuggingFace 拿 gguf 后 ollama create
ollama run jarvis-brain "你好"     # 确认本机模型能跑
```

模型下载与训练细节见 [AGENT_CONFIG.md](AGENT_CONFIG.md)。

## 三、许可

公开部分：文档、AGENT 源码、配置模板（MIT）。
私有内容：模型权重、训练数据、LoRA 适配器、训练脚本。详见 [NOTICE.md](NOTICE.md)。
