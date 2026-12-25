# Jarvis Brain AGENT 配置

配套 AGENT 是 `agent-sanqiu/`（三秋）。本文件说明它的配置项、数据位置和本地模型的接法。

## 默认配置

`agent-sanqiu/server.py` 的 `DEFAULTS`：

```json
{
  "base": "http://127.0.0.1:11434/v1",
  "model": "jarvis-brain",
  "key": "",
  "theme": "dark"
}
```

`base` 是本机地址（`127.0.0.1` / `localhost` / `0.0.0.0`）时不用填 `key`，直接可用。
`base` 含 `:11434` 时，后端走 Ollama 原生 `POST /api/chat` + `think: false`，并启用文本式工具协议（`<tool_call>{...}</tool_call>`）；其它地址走 OpenAI 兼容 `tools` 结构化调用。

## 修改配置

界面里改（左下角「设置」→ 服务商预设 / Base URL / 模型 / Key → 测试连接），或直接编辑：

`%APPDATA%\Sanqiu\config.json`

```json
{"base": "http://127.0.0.1:11434/v1", "model": "jarvis-brain", "key": "", "theme": "dark"}
```

| 字段 | 作用 |
| --- | --- |
| `base` | OpenAI 兼容接口地址，结尾带 `/v1` |
| `model` | 模型名，本地即 Ollama 里的模型名 |
| `key` | API Key，本机地址可留空；留空保存表示不修改 |
| `theme` | `dark` / `light` |

## 环境变量

| 变量 | 作用 |
| --- | --- |
| `SANQIU_PORT` | 后端监听端口（默认 18770；Electron 启动时自动挑空闲端口） |
| `SANQIU_DATA` | 数据目录（默认 `%APPDATA%\Sanqiu`） |
| `SANQIU_PYTHON` | 指定 Python 解释器路径 |
| `SANQIU_GPU=1` | 打开硬件加速（默认关闭，避免部分 GPU 驱动下文字发虚） |
| `SANQIU_OPAQUE=0` | 切回透明窗口（默认不透明，透明窗口文字也会发虚） |
| `SANQIU_OLLAMA_TOOLS=1` | 走结构化 `tools` 传参（默认走文本工具协议） |

## 本地模型（Ollama）

公开版 GGUF 在 [Release model-v5](https://github.com/qq996741212/jarvis-brain/releases/tag/model-v5)（最新两版 v6/v7 仅作者自用，不公开）。一条命令装好：

```bash
python fetch_model.py          # 下载 → 校验 sha256 → ollama create jarvis-brain
```

手动装：

```bash
ollama serve                      # 默认 127.0.0.1:11434
ollama create jarvis-brain -f Modelfile-v5   # gguf 与 Modelfile 放同一目录
ollama list                       # 模型名需与 config.json 的 model 一致
curl http://127.0.0.1:11434/api/tags
```

- 模型文件（gguf 等）和训练脚本不进本仓库，见 [NOTICE.md](NOTICE.md)。
- 本地小模型建议 `think: false`（后端已默认传），否则思考内容会挤进正文。
- 本机模型跑不起来时，先单独验证 `curl -X POST http://127.0.0.1:11434/api/chat -d '{"model":"jarvis-brain","messages":[{"role":"user","content":"hi"}],"stream":false}'`；Ollama 报 500 多半是它的推理进程（`llama-server.exe`）缺失或路径不对，而不是 AGENT 的问题。

## 数据位置

`%APPDATA%\Sanqiu\`

- `config.json` 接口、模型、Key（仅本机明文）
- `sessions.json` 会话（最多 60 条）
- `memory.md` 长期记忆
- `sanqiu.log` 启动/运行日志
