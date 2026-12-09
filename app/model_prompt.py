"""生成"让 WorkBuddy 下载模型和运行库"的提示词。路径不写死盘符，按脚本所在目录自动定位。"""


def build_prompt():
    """返回可直接粘贴给 WorkBuddy 的提示词。"""
    return '''请帮我下载"视频自动中文配音工具"所需的 4 个模型/权重，以及 torch 运行库（共 5 项），不要改动文件名或目录结构。总下载量约 16 GB（模型约 12 GB + torch 约 4 GB）。

操作方式：
1. 把下面脚本保存为"下载模型.py"，放到工具安装目录（与 启动程序.bat 同级，即包含 app 文件夹的目录）。
2. 运行该脚本。脚本以自身所在目录为安装目录，不写死任何盘符。

必须下载到以下相对路径（相对工具安装目录）：
1. models/CosyVoice3-0.5B/        （CosyVoice3-0.5B 整个模型目录）
2. models/faster-whisper-large-v3-turbo/  （faster-whisper-large-v3-turbo 整个模型目录）
3. models/Qwen2.5-7B-Instruct-Q4_K_M.gguf  （单个 GGUF 文件）
4. models/demucs/hub/checkpoints/955717e8-8726e21a.th  （htdemucs 权重）
5. runtime/python/Lib/site-packages/torch/  （torch 2.14.1+cu126 运行库，含 CUDA 运行库）
   注意：torch 必须解压到 runtime/python/Lib/site-packages/，不要放进 models/，也不要装到系统 Python 或 C 盘用户目录。
   若该目录已有 torch/__init__.py，脚本会跳过，不重复下载。

要求：
- 用 modelscope / huggingface_hub / urllib 下载均可；模型不要放到 C 盘缓存或其他目录。
- 若缺少 modelscope、huggingface_hub，可先在系统 Python 里 pip 安装；torch 用下方 zipfile 直接解压，不需要 pip。
- 下载完成后逐个检查文件存在且大小 > 0，并报告结果。
- 若脚本不在工具安装目录运行，请先把它移到工具安装目录再执行；不要用当前对话工作目录代替。

可执行示例代码：
```python
from pathlib import Path
import hashlib, urllib.request, zipfile

ROOT = Path(__file__).resolve().parent   # 脚本所在目录 = 工具安装目录
MODELS = ROOT / "models"
SITE = ROOT / "runtime" / "python" / "Lib" / "site-packages"
MODELS.mkdir(parents=True, exist_ok=True)
SITE.mkdir(parents=True, exist_ok=True)

# 1) CosyVoice3-0.5B
from modelscope import snapshot_download
snapshot_download("FunAudioLLM/CosyVoice3-0.5B",
                  local_dir=str(MODELS / "CosyVoice3-0.5B"))

# 2) faster-whisper-large-v3-turbo
snapshot_download("pengzhendong/faster-whisper-large-v3-turbo",
                  local_dir=str(MODELS / "faster-whisper-large-v3-turbo"))

# 3) Qwen2.5-7B-Instruct-Q4_K_M.gguf
from huggingface_hub import hf_hub_download
hf_hub_download(repo_id="bartowski/Qwen2.5-7B-Instruct-GGUF",
                filename="Qwen2.5-7B-Instruct-Q4_K_M.gguf",
                local_dir=str(MODELS))

# 4) demucs htdemucs 权重
ckpt = MODELS / "demucs" / "hub" / "checkpoints" / "955717e8-8726e21a.th"
ckpt.parent.mkdir(parents=True, exist_ok=True)
urllib.request.urlretrieve(
    "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/955717e8-8726e21a.th",
    str(ckpt))

# 5) torch 2.14.1+cu126（解压到 runtime/python/Lib/site-packages/）
if not (SITE / "torch" / "__init__.py").exists():
    whl = ROOT / "torch-2.14.1+cu126-cp310-cp310-win_amd64.whl"
    url = ("https://download-r2.pytorch.org/whl/cu126/"
           "torch-2.14.1%2Bcu126-cp310-cp310-win_amd64.whl")
    sha = "f3ec1126a975ac573f691e8cf1001051a96a14f8d27a75365f56173d801424d7"
    if not whl.exists():
        urllib.request.urlretrieve(url, str(whl))
    h = hashlib.sha256()
    with open(whl, "rb") as f:
        for chunk in iter(lambda: f.read(8 * 1024 * 1024), b""):
            h.update(chunk)
    if h.hexdigest() != sha:
        raise RuntimeError("torch wheel 校验失败，请删除后重新下载")
    with zipfile.ZipFile(whl) as z:
        z.extractall(SITE)
    whl.unlink()

# 校验
for p in [MODELS / "CosyVoice3-0.5B" / "llm.pt",
          MODELS / "faster-whisper-large-v3-turbo" / "model.bin",
          MODELS / "Qwen2.5-7B-Instruct-Q4_K_M.gguf", ckpt,
          SITE / "torch" / "__init__.py"]:
    print(p.relative_to(ROOT), p.exists() and p.stat().st_size > 0)
```
'''
