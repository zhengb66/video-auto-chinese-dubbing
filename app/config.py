"""路径配置：开发模式与安装模式共用同一套目录结构。"""
import os, sys, json

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(APP_DIR)
SETTINGS_FILE = os.path.join(APP_DIR, 'settings.json')

DEFAULT = {
    'python': 'runtime/python/python.exe',
    'ffmpeg': 'runtime/ffmpeg/ffmpeg.exe',
    'ffprobe': 'runtime/ffmpeg/ffprobe.exe',
    'demucs_python': 'runtime/python/python.exe',
    'torch_home': 'models/demucs',
    'llama_dir': 'runtime/llama',
    'llama_exe': 'runtime/llama/llama-server.exe',
    'model_cosyvoice': 'models/CosyVoice3-0.5B',
    'model_whisper': 'models/faster-whisper-large-v3-turbo',
    'model_qwen': 'models/Qwen2.5-7B-Instruct-Q4_K_M.gguf',
    'cosyvoice_src': 'runtime/CosyVoice',
    'output_dir': 'output',
}


def load():
    cfg = dict(DEFAULT)
    if os.path.exists(SETTINGS_FILE):
        try:
            cfg.update(json.load(open(SETTINGS_FILE, encoding='utf-8')))
        except Exception:
            pass
    out = {}
    for k, v in cfg.items():
        if isinstance(v, bool):
            out[k] = v
        else:
            out[k] = v if os.path.isabs(v) else os.path.normpath(os.path.join(ROOT, v))
    return out
