# 视频自动中文配音工具（精简版）

绿色版程序与必要运行时。**不含模型、不含 torch 2.14.1+cu126**，首次使用需按程序「设置」中的提示词下载，总容量约 16 GB。

> 强烈建议使用 6G 以上的 Nvidia 卡。CPU 模式极慢，一晚上可能无法完成一部影片。

## 快速开始

1. 把本目录拷贝到任意磁盘，双击 `启动程序.bat`。
2. 点顶部「设置」，复制提示词，粘贴到 WorkBuddy 对话，下载 5 项内容：
   - 4 个模型/权重 → `models/`
   - torch 2.14.1+cu126 → `runtime/python/Lib/site-packages/torch/`
3. 添加视频，点「开始处理」。

缺少模型或运行库时，程序会在启动时提示，不会崩溃。

## 目录

```
app/        程序代码
runtime/    内置 Python、ffmpeg、llama.cpp、CosyVoice 源码（不含 torch）
models/     首次下载后生成，存放模型与权重
output/     运行时生成，存放成片与中间文件
```

## 设备策略

- NVIDIA 显卡且显存 ≥ 6 GB → CUDA
- AMD 显卡且显存 ≥ 6 GB → Vulkan（仅翻译阶段）
- 其余 → CPU（不推荐用于整片处理）

更多细节见 `使用说明.txt` 与 `程序架构.md`。
