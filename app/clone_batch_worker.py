"""CosyVoice3 批量克隆：模型只加载一次，循环逐句生成。

比"每句起一个进程重新加载 5GB 模型"快几十倍。
用法: python clone_batch_worker.py <meta.json> <模型目录> <参考音目录> <输出目录>
输出 PROGRESS=JSON 行供 GUI 显示进度。
"""
import sys, os, json, time

import numpy as np

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(os.path.join(root, 'runtime', 'CosyVoice', 'third_party', 'Matcha-TTS'))
sys.path.append(os.path.join(root, 'runtime', 'CosyVoice'))
os.environ.setdefault('TOKENIZERS_PARALLELISM', 'false')

import torch
import soundfile as sf
from cosyvoice.cli.cosyvoice import AutoModel

# 降低个性化：保留每句原声参考音色，但要求标准普通话、平稳语气。
INSTRUCT = ('You are a helpful assistant. '
            '请用标准的普通话朗读，语气平稳自然，语速均匀，'
            '不要夸张的情绪和个人特色。<|endofprompt|>')
# 逐句响度归一化目标：RMS 0.03 接近原片人声，峰值限 0.9 防削波。
TARGET_RMS = 0.03
PEAK_LIMIT = 0.90


def normalize(audio):
    """把单句音频缩放至统一响度，返回 (audio, rms, peak)。"""
    a = np.asarray(audio, dtype=np.float32)
    if a.size == 0:
        return a, 0.0, 0.0
    rms = float(np.sqrt(np.mean(a * a)))
    peak = float(np.max(np.abs(a)))
    if rms < 1e-8 or peak < 1e-8:
        return a, rms, peak
    gain = min(TARGET_RMS / rms, PEAK_LIMIT / peak)
    return (a * gain).astype(np.float32), rms, peak

meta_path, model_dir, ref_dir, out_dir = sys.argv[1:5]
meta = json.load(open(meta_path, encoding='utf-8'))
os.makedirs(out_dir, exist_ok=True)

t0 = time.time()
model = AutoModel(model_dir=model_dir)
print('MODEL_LOAD=' + str(round(time.time() - t0, 1)), flush=True)

todo = [i for i, x in enumerate(meta) if not x.get('_skip')]
n = len(todo)
for k, i in enumerate(todo):
    x = meta[i]
    dst = os.path.join(out_dir, f'line_{i:04d}.wav')
    if os.path.exists(dst) and os.path.getsize(dst) > 2000:
        print('PROGRESS=' + json.dumps({'k': k + 1, 'n': n, 'i': i, 'skip': True,
                                        't': x.get('start', 0)}), flush=True)
        continue
    ref = os.path.join(ref_dir, f'ref_{i:04d}.wav')
    text = x['cn'].strip()
    try:
        with torch.inference_mode():
            chunks = list(model.inference_instruct2(text, INSTRUCT, ref, stream=False))
        if chunks:
            audio = chunks[0]['tts_speech'].squeeze(0).cpu().numpy()
            audio, rms, peak = normalize(audio)
            sf.write(dst, audio, model.sample_rate)
        print('PROGRESS=' + json.dumps({'k': k + 1, 'n': n, 'i': i, 'ok': True,
                                        'rms': round(rms, 4), 't': x.get('start', 0)}), flush=True)
    except Exception as e:
        print('PROGRESS=' + json.dumps({'k': k + 1, 'n': n, 'i': i, 'ok': False,
                                        'err': str(e)[:120], 't': x.get('start', 0)}), flush=True)

print('ALL DONE', flush=True)
