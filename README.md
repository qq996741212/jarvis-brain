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

## 二、本地模型（GGUF）

权重不进 git（约 1.11 GB）。下面这块由 `tools/publish_public_model.py` 自动维护，元数据在 [`models.json`](models.json)：

<!-- MODEL-BLOCK:START -->
公开版通过 GitHub Release 分发（权重不进 git，约 2.08 GB）：

| 版本 | 状态 | 下载 |
| --- | --- | --- |
| **v14** | 当前公开的最新版 | [model-v14](https://github.com/qq996741212/jarvis-brain/releases/tag/model-v14)：`jarvis-brain-v14-q3.gguf` + `.sha256` + `Modelfile-v14` |
| v15、v16 | 最新两版，仅作者自用 | 不公开 |
| v13、v12、v11、v10、v9、v8、v7、v6、v5、v4、v2、v1 | 更早版本（未单独发布） | 需要再发请提 issue |

**分发规则**：最新两版（目前 v15、v16）只留自用；从倒数第三版起公开，以后每训练出一个新版本就自动公开 v(n-2) 及更早。

当前公开版元数据在 [`models.json`](models.json)，`fetch_model.py` 就按它拉取。
<!-- MODEL-BLOCK:END -->

**一条命令装好本地模型**（下载 → 校验 sha256 → `ollama create`）：

```bash
cd agent-sanqiu
python fetch_model.py          # 或双击「拉取本地模型.bat」；按 models.json 拉最新公开版并注册为 jarvis-brain
```

也可以手动：下 gguf 和对应 `Modelfile-vN` 到同一目录，`ollama create jarvis-brain -f Modelfile-vN`，然后 `ollama run jarvis-brain "你好"` 确认能跑。

模型版本、参数、训练细节见 [AGENT_CONFIG.md](AGENT_CONFIG.md)。

## 三、许可

公开部分：文档、AGENT 源码（MIT）、**倒数第三版及更早**的模型权重（GGUF，见上）。
私有内容：**最新两版**模型权重、训练数据、LoRA 适配器、训练脚本。详见 [NOTICE.md](NOTICE.md)。
