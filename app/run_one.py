"""处理单个视频的入口。

关键：GUI 由 pythonw.exe 启动（无控制台），流水线内的 python.exe / ffmpeg /
llama-server 等控制台子进程默认会各自弹出一个黑窗口；同时 Windows 中文环境下
子进程 stdout 默认按 GBK 编码输出，而 GUI 用 UTF-8 读取，造成中文乱码。
这里在入口处一次性把所有 subprocess 启动改成「不创建窗口 + UTF-8 输出」。
"""
import os, sys, subprocess

APP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APP)

_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
_OrigPopen = subprocess.Popen


class _QuietPopen(_OrigPopen):
    def __init__(self, *args, **kwargs):
        if os.name == 'nt':
            kwargs['creationflags'] = kwargs.get('creationflags', 0) | _NO_WINDOW
        env = kwargs.get('env')
        if env is None:
            env = os.environ.copy()
            kwargs['env'] = env
        env['PYTHONIOENCODING'] = 'utf-8'
        env['PYTHONUTF8'] = '1'
        super().__init__(*args, **kwargs)


subprocess.Popen = _QuietPopen
os.environ['PYTHONIOENCODING'] = 'utf-8'
os.environ['PYTHONUTF8'] = '1'

import config, pipeline

video, outdir, workdir, settings = sys.argv[1:5]
if os.path.exists(settings):
    config.SETTINGS_FILE = settings
cfg = config.load()
pipe = pipeline.Pipeline(cfg, video, outdir, workdir)
pipe.run_all()
