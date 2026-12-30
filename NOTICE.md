# Jarvis Brain 许可声明

## 模型权重分发规则

<!-- MODEL-BLOCK:START -->
- **最新两版只留作者自用，不公开**（目前是 v15、v16）。
- **倒数第三版及更早公开**（目前最新公开版为 v14，见 [model-v14](https://github.com/qq996741212/jarvis-brain/releases/tag/model-v14)；元数据在 `models.json`）。
- 以后每次训练出新版本，按同样规则自动公开 v(n-2) 及更早，最新两版始终不公开。
<!-- MODEL-BLOCK:END -->

## 公开部分

- 说明文档与配置模板
- `agent-sanqiu/` 桌面 AGENT 源码（MIT）
- 公开版模型权重（GGUF）与配套 `Modelfile`

## 私有内容（不在本仓库）

- 最新两版模型权重（*.gguf）
- 训练数据、训练脚本
- 训练输出和 LoRA 适配器

权重仅限个人非商业使用；再分发请保留 `Modelfile` 与本说明。
