"""设备自适应决策（绿色版）：按显卡类型与显存选择后端。

规则：
- NVIDIA 且显存 >= 6GB → CUDA：whisper float16 / demucs cuda / llama -ngl 99
- AMD    且显存 >= 6GB → Vulkan：llama --device Vulkan；whisper/demucs 走 CPU
- 其余（含 Intel 核显、显存不足、无独显）→ 全部 CPU

说明：CTranslate2(faster-whisper) 与 torch(demucs/CosyVoice) 在 Windows 上
没有 Vulkan/ROCm 后端，所以 AMD 只有 llama 翻译能用 Vulkan，其余阶段只能用 CPU。
这是底层库限制，不是本程序选择。

不依赖安装器或注册表写入，拷贝到任意盘符均可运行。
"""
import os, subprocess, re

MIN_VRAM_GB = 6.0
NOWIN = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000) if os.name == 'nt' else 0
_CACHE = None

# 手动覆盖：设置环境变量 DUBBING_MODE=cuda|vulkan|cpu 可强制指定（排障用）
_OVERRIDE = (os.environ.get('DUBBING_MODE') or '').strip().lower()


def _nvidia_smi():
    """ nvidia-smi 给出准确的 NVIDIA 显存（MB）。"""
    try:
        r = subprocess.run(['nvidia-smi', '--query-gpu=name,memory.total',
                            '--format=csv,noheader,nounits'],
                           capture_output=True, text=True, timeout=8, creationflags=NOWIN)
        for line in (r.stdout or '').strip().splitlines():
            parts = [p.strip() for p in line.split(',')]
            if len(parts) >= 2:
                return parts[0], float(parts[1]) / 1024.0
    except Exception:
        pass
    return None


def _all_gpus_registry():
    """从注册表 qwMemorySize 读取所有显卡显存（64 位，AMD 也准）。"""
    ps = (
        "$k='HKLM:\\SYSTEM\\CurrentControlSet\\Control\\Class\\"
        "{4d36e968-e325-11ce-bfc1-08002be10318}'; "
        "Get-ChildItem $k -ErrorAction SilentlyContinue | "
        "Where-Object {$_.PSChildName -match '^\\d+$'} | ForEach-Object { "
        "$n=$_.GetValue('DriverDesc'); $v=$_.GetValue('HardwareInformation.qwMemorySize'); "
        "if($n -and $v){ \"$n|$([math]::Round($v/1GB,2))\" } }"
    )
    out = []
    try:
        r = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', ps],
                           capture_output=True, text=True, timeout=15, creationflags=NOWIN)
        for line in (r.stdout or '').splitlines():
            parts = line.strip().split('|')
            if len(parts) >= 2:
                try:
                    out.append((parts[0].strip(), float(parts[1])))
                except Exception:
                    pass
    except Exception:
        pass
    return out


def _vendor(name):
    if re.search(r'NVIDIA|GeForce|RTX|GTX|Quadro|Tesla', name, re.I):
        return 'nvidia'
    if re.search(r'AMD|Radeon|RADEON|RX\s?\d|Vega', name, re.I):
        return 'amd'
    return 'other'


def detect():
    """返回 dict：vendor / name / vram_gb / mode / reason。结果缓存。"""
    global _CACHE
    if _CACHE is not None:
        return _CACHE

    nv = _nvidia_smi()
    if nv:
        name, vram = nv
        vendor = 'nvidia'
    else:
        name, vram, vendor = '', 0.0, 'other'
        candidates = _all_gpus_registry()
        # 优先独显：AMD 排在 Intel 前；排除虚拟/基础显示适配器
        for n, v in candidates:
            if re.search(r'Basic Display|Microsoft Remote|Virtual|RDP|Miracast', n, re.I):
                continue
            vend = _vendor(n)
            rank = {'amd': 2, 'nvidia': 2, 'other': 1}.get(vend, 0)
            if rank >= 2 or not name:
                name, vram, vendor = n, v, vend

    enough = vram >= MIN_VRAM_GB
    shown = re.sub(r'^NVIDIA\s+', '', name) if vendor == 'nvidia' else name
    if _OVERRIDE in ('cuda', 'vulkan', 'cpu'):
        mode, reason = _OVERRIDE, f'环境变量 DUBBING_MODE={_OVERRIDE} 强制指定'
    elif vendor == 'nvidia' and enough:
        mode, reason = 'cuda', f'NVIDIA {shown} 显存 {vram:.1f}GB ≥ {MIN_VRAM_GB}GB'
    elif vendor == 'amd' and enough:
        mode, reason = 'vulkan', f'AMD {shown} 显存 {vram:.1f}GB ≥ {MIN_VRAM_GB}GB'
    else:
        mode = 'cpu'
        if vendor == 'nvidia' or vendor == 'amd':
            reason = f'{shown} 显存 {vram:.1f}GB < {MIN_VRAM_GB}GB，回退 CPU'
        elif name:
            reason = f'{vendor} 显卡 {shown}（{vram:.1f}GB），不满足加速条件'
        else:
            reason = '未检测到可用独显，使用 CPU'

    _CACHE = dict(vendor=vendor, name=name, vram_gb=round(vram, 1), mode=mode, reason=reason)
    return _CACHE


def mode():
    return detect()['mode']


def whisper_device():
    """(device, compute_type)。AMD 无 Vulkan 后端，只能 CPU int8。"""
    return ('cuda', 'float16') if mode() == 'cuda' else ('cpu', 'int8')


def demucs_device():
    return 'cuda' if mode() == 'cuda' else 'cpu'


def llama_gpu_modes():
    """llama-server 尝试顺序：CUDA → Vulkan → CPU。

    注意：本包 llama-server 是纯 Vulkan 构建（--list-devices 仅列 Vulkan0，
    连 NVIDIA 卡也识别为 Vulkan0），因此 -ngl 99 即自动走 Vulkan。
    不要写 '--device Vulkan'（无效设备名，会导致进程直接退出并静默回退 CPU），
    也不要硬编码 'Vulkan0'（换机器设备编号可能不同）。
    """
    m = mode()
    if m in ('cuda', 'vulkan'):
        return [['-ngl', '99'], ['-ngl', '0']]
    return [['-ngl', '0']]


def has_vulkan_runtime(llama_dir):
    try:
        return any(f.lower() == 'ggml-vulkan.dll' for f in os.listdir(llama_dir))
    except Exception:
        return False


def summary():
    d = detect()
    label = {'cuda': 'CUDA (NVIDIA)', 'vulkan': 'Vulkan (AMD)', 'cpu': 'CPU'}[d['mode']]
    return f'{label} — {d["reason"]}'


def no_window_flags():
    return NOWIN


def apply_env_guard():
    """CPU 模式下隐藏所有 CUDA 设备，确保 CosyVoice/torch 也不会走 GPU。

    注意：本环境 torch 2.14 下 CUDA_VISIBLE_DEVICES='' 并不能真正禁用 CUDA
    （is_available() 仍为 True），必须用 '-1'。模块加载时自动应用，
    所有子进程继承该环境变量。
    """
    if mode() == 'cpu':
        os.environ['CUDA_VISIBLE_DEVICES'] = '-1'


apply_env_guard()


if __name__ == '__main__':
    import json
    print(json.dumps(detect(), ensure_ascii=False, indent=2))
    print('summary:', summary())
    print('whisper:', whisper_device(), 'demucs:', demucs_device(), 'llama:', llama_gpu_modes())
