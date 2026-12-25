# Jarvis Brain AGENT 配置

## 模型配置

本地训练的模型配置，用于 jarvis-brain 项目。

**当前模型：**
- `Qwen3-1.7B` - 本地训练的轻量级模型

**模型格式：**
- GGUF 格式（`.gguf`）- 小文件，适合本地运行
- HuggingFace 格式（`.safetensors`）- 大文件，需要 HuggingFace 环境

## 模型下载

由于模型文件较大（通常 1-10GB），不在本仓库直接提供。请按以下方式获取：

### 从 HuggingFace 下载

```bash
pip install huggingface-cli
huggingface-cli download your-username/jarvis-brain-Qwen3-1.7B --local-dir models/Qwen3-1.7B
```

### 从网盘下载

- 链接: `https://example.com/jarvis-brain-models`
- 提取码: `jarvis`

### 自行训练

```bash
python train_lora.py --config configs/qwen3-1.7b-lora.yaml
```

## AGENT 配置参考

以下是从 `jarvis-skydive/config.json` 中提取的核心配置：

```json
{
  "voice_model": "deepseek-flash",
  "voice_provider": "deepseek",
  "voice_fallback_model": null,
  "voice_fallback_provider": null,
  "voice_direct": true,
  "voice_direct_base": "https://api.deepseek.com",
  "voice_toolsets": "terminal,file,web,computer_use",
  "voice_local_brain": true
}
```

## 模型目录结构

```
models/
├── Qwen3-1.7B/
│   ├── model-00001-of-00002.safetensors
│   ├── model-00002-of-00002.safetensors
│   ├── config.json
│   ├── tokenizer.json
│   └── ...
```

## 许可

详见 [NOTICE.md](NOTICE.md)
