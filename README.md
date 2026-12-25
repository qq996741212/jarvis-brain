# Jarvis Brain

本地大语言模型仓库，包含训练配置、AGENCY 说明和使用指南。

## 模型说明

本仓库包含 Jarvis 系列语言模型的训练配置和说明文档。

**当前包含模型：**
- `Qwen3-1.7B` - 本地训练的轻量级模型（需自行下载模型文件）

**模型文件获取：**

由于模型文件较大（通常 1-10GB），不在本仓库直接提供。请按以下方式获取：

1. **从 HuggingFace 下载：**
   ```bash
   pip install huggingface-cli
   huggingface-cli download your-username/jarvis-brain-Qwen3-1.7B --local-dir models/Qwen3-1.7B
   ```

2. **从网盘下载：**
   - 链接: [https://example.com/jarvis-brain-models](https://example.com/jarvis-brain-models)
   - 提取码: `jarvis`

3. **自行训练：**
   ```bash
   python train_lora.py --config configs/qwen3-1.7b-lora.yaml
   ```

## 结构说明

- `models/` - 本地模型文件目录（大文件，`.gitignore` 排除）
- `AGENT_CONFIG.md` - AGENT 配置说明
- `tools/` - 第三方工具（`.gitignore` 排除）
- `.venv/` - Python 虚拟环境（`.gitignore` 排除）

## 许可

详见 [NOTICE.md](NOTICE.md)

## 使用方法

1. 克隆本仓库
2. 下载模型文件到 `models/Qwen3-1.7B/`
3. 配置 AGENT_CONFIG.md 中的参数
4. 运行 `jarvis-skydive` 项目（需单独克隆）