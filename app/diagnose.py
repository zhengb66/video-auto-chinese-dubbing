"""环境诊断：排查 torch DLL 加载失败（WinError 1114）等原因。
由根目录「诊断环境.bat」调用，结果写入 诊断报告.txt 并显示在窗口。
"""
import os, sys, platform, subprocess, datetime, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
lines = []


def log(s=''):
    lines.append(str(s))
    print(s)


log('=== 视频配音工具 环境诊断 ===')
log(f'生成时间: {datetime.datetime.now():%Y-%m-%d %H:%M:%S}')
log(f'程序目录: {ROOT}')
log(f'Python: {sys.version.split()[0]}  ({sys.executable})')
log(f'系统: {platform.platform()}')

try:
    r = subprocess.run(['powershell', '-NoProfile', '-Command',
                        '(Get-CimInstance Win32_Processor).Name'],
                       capture_output=True, text=True, timeout=15,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    cpu = (r.stdout or '').strip()
except Exception:
    cpu = '未知'
log(f'CPU: {cpu}')

log('')
log('--- 关键 DLL 检查 ---')
sysroot = os.environ.get('SystemRoot', 'C:\\Windows')
checks = [
    ('c10.dll（绿色版）', os.path.join(ROOT, 'runtime/python/Lib/site-packages/torch/lib/c10.dll')),
    ('torch_cpu.dll（绿色版）', os.path.join(ROOT, 'runtime/python/Lib/site-packages/torch/lib/torch_cpu.dll')),
    ('MSVCP140.dll（绿色版）', os.path.join(ROOT, 'runtime/python/MSVCP140.dll')),
    ('VCRUNTIME140.dll（绿色版）', os.path.join(ROOT, 'runtime/python/VCRUNTIME140.dll')),
    ('MSVCP140.dll（系统）', os.path.join(sysroot, 'System32/MSVCP140.dll')),
    ('dbghelp.dll（系统）', os.path.join(sysroot, 'System32/dbghelp.dll')),
    ('llama/MSVCP140.dll', os.path.join(ROOT, 'runtime/llama/MSVCP140.dll')),
    ('llama/VCRUNTIME140.dll', os.path.join(ROOT, 'runtime/llama/VCRUNTIME140.dll')),
    ('llama-server.exe', os.path.join(ROOT, 'runtime/llama/llama-server.exe')),
    ('翻译模型 gguf', os.path.join(ROOT, 'models/Qwen2.5-7B-Instruct-Q4_K_M.gguf')),
]
for name, p in checks:
    log(f'  {name}: {"存在" if os.path.exists(p) else "缺失"}')

log('')
log('--- torch 导入测试 ---')
os.environ['PATH'] = os.path.join(ROOT, 'runtime/python') + os.pathsep + os.environ.get('PATH', '')
sys.path.insert(0, os.path.join(ROOT, 'runtime/python/Lib/site-packages'))
try:
    import torch
    log(f'  torch 导入成功: {torch.__version__}')
    log(f'  CUDA 可用: {torch.cuda.is_available()}')
    try:
        log(f'  CPU 指令集能力: {torch.backends.cpu.get_cpu_capability()}')
    except Exception:
        pass
    log(f'  运算测试: {torch.ones(2, 2).sum().item()} (应为 4.0)')
except Exception as e:
    log(f'  torch 导入失败: {type(e).__name__}: {e}')
    log(traceback.format_exc()[-2000:])

log('')
log('--- 判断提示 ---')
log('  若 DLL 均存在但 torch 仍报 [WinError 1114]，')
log('  基本可判定为 CPU 不支持 AVX2 指令集（torch 2.x 硬性要求）。')
log('  请把上面 CPU 型号发给技术支持。')

report = os.path.join(ROOT, '诊断报告.txt')
try:
    with open(report, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    print(f'\n报告已保存: {report}')
except Exception as e:
    print(f'报告保存失败: {e}')
