"""硬件配置检测：安装器与启动时共用。最低要求基于实际流水线需求。

v1.8 绿色版：设备决策统一由 device_helper 负责（显卡类型 + 显存门槛），
checker 只显示检测结果，不再重复一套显卡判断逻辑。
"""
import os, platform
import device_helper

MIN_RAM_GB = 12          # 推荐值，不再是硬性门槛
MIN_DISK_GB = 24         # 硬性门槛：模型与中间产物需要空间
MIN_CPU_CORES = 6        # 推荐值，不再是硬性门槛


def _mem_gb():
    try:
        import psutil
        return psutil.virtual_memory().total / 1024**3
    except Exception:
        pass
    try:
        import ctypes
        class MS(ctypes.Structure):
            _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong),
                        ('ullTotalPhys', ctypes.c_ulonglong), ('ullAvailPhys', ctypes.c_ulonglong),
                        ('ullTotalPageFile', ctypes.c_ulonglong), ('ullAvailPageFile', ctypes.c_ulonglong),
                        ('ullTotalVirtual', ctypes.c_ulonglong), ('ullAvailVirtual', ctypes.c_ulonglong),
                        ('ullAvailExtendedVirtual', ctypes.c_ulonglong)]
        m = MS(); m.dwLength = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.ullTotalPhys / 1024**3
    except Exception:
        return 0.0


def check(disk_path=None):
    """返回 (是否通过, 检查项列表)。每项: dict(name, value, ok, need, hint)"""
    items = []
    ncores = os.cpu_count() or 0
    ram = _mem_gb()
    if disk_path:
        try:
            free = shutil_disk_gb(disk_path)
        except Exception:
            free = 0.0
    else:
        try:
            free = shutil_disk_gb(os.path.splitdrive(os.path.abspath('.'))[0] + '\\')
        except Exception:
            free = 0.0

    # CPU / 内存只作参考，不再限制运行：低配机器也允许尝试，走 CPU 模式（只是更慢）。
    items.append(dict(name='CPU 核心数', value=f'{ncores} 核', ok=True,
                      need='无硬性要求',
                      hint=f'推荐 ≥ {MIN_CPU_CORES} 核；低于推荐值可尝试 CPU 模式，速度较慢'))

    items.append(dict(name='内存', value=f'{ram:.1f} GB', ok=True,
                      need='无硬性要求',
                      hint=f'推荐 ≥ {MIN_RAM_GB} GB；内存偏小可尝试 CPU 模式，速度较慢'))

    # 设备模式由 device_helper 统一决策：NVIDIA≥6G→CUDA，AMD≥6G→Vulkan，否则 CPU。
    dev = device_helper.detect()
    gpu_ok = True  # 任何显卡都能运行，只是模式不同
    items.append(dict(name='显卡与加速',
                      value=f'{dev["name"] or "未检测到独显"}' +
                            (f' / {dev["vram_gb"]:.1f} GB' if dev['name'] else ''),
                      ok=gpu_ok,
                      need='自动选择 CUDA / Vulkan / CPU',
                      hint=device_helper.summary()))

    disk_ok = free >= MIN_DISK_GB
    items.append(dict(name='可用磁盘空间', value=f'{free:.1f} GB', ok=disk_ok,
                      need=f'≥ {MIN_DISK_GB} GB', hint='安装目录所在磁盘'))

    win_ok = platform.system() == 'Windows'
    items.append(dict(name='操作系统', value=platform.platform(), ok=win_ok,
                      need='Windows 10 / 11 64位', hint=''))

    passed = all(i['ok'] for i in items)
    return passed, items


def shutil_disk_gb(path):
    import shutil
    return shutil.disk_usage(path).free / 1024**3


if __name__ == '__main__':
    ok, rows = check()
    for r in rows:
        print('OK ' if r['ok'] else 'BAD', r['name'], r['value'], r['need'])
    print('PASS' if ok else 'FAIL')
