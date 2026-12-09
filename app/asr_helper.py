"""台词听写：静音分割模式（VAD 找人声段，逐段交给 Whisper）。
关键：不给 initial_prompt，禁止祈使句，否则模型会复述成台词。

语言策略：默认由 Whisper 自动检测（ASR_LANGUAGE=None），不再强制日语。
这样片中偶发的韩语/英语台词不会被写成静音或乱听成日文假名。
若某部片子确认全片日语且自动检测不稳，可把 ASR_LANGUAGE 改回 'ja'。

v1.2 修复：30 秒块若整块直接转写，Whisper 会在无对白/长静音处把一句短句
重复铺满整块（如 16:48 的「おめでとうございます」铺满 30 秒，后面真对白全丢）。
现改为块内开启 VAD 过滤静音 + 低阈值捕捉轻声，并对残留超长段用 5 秒滑窗重听。
"""
import os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from device_helper import whisper_device

# None = 自动检测语言（默认）；如需强制日语改为 'ja'。
ASR_LANGUAGE = None

def transcribe_vad(cfg, wav, total, progress):
    """静音分割模式（不用 OCR，也不按固定 30 秒块）。
    先用 VAD 找到全片真正有人声的片段，按停顿合并成 0.3~8 秒的自然语句，
    再逐段交给 Whisper。避免固定块把静音误当对白，也避免 OCR 窗口切断句子。
    """
    os.environ['PATH'] = os.path.join(cfg['python_dir'], 'Lib', 'site-packages', 'torch', 'lib') + os.pathsep + os.environ.get('PATH', '')
    from faster_whisper import WhisperModel
    from faster_whisper.audio import decode_audio
    from faster_whisper.vad import get_speech_timestamps, VadOptions
    dev, ctype = whisper_device()
    model = WhisperModel(cfg['model_whisper'], device=dev, compute_type=ctype)

    opt = VadOptions(threshold=0.3, min_silence_duration_ms=300,
                     speech_pad_ms=250, min_speech_duration_ms=120,
                     max_speech_duration_s=10)
    audio = decode_audio(wav, sampling_rate=16000)
    sr = 16000
    # v1.3：去掉手动 10s 分窗。Silero 是有状态 LSTM，每次分块调用都会重置状态，
    # 落在窗口边缘的短句会漏检（实测金田一002 16:33「見て!見て!」整句丢失）。
    # faster-whisper 的 get_speech_timestamps 官方用途就是整段长音频，
    # 内部一次性送进 ONNX 模型、状态连续，无需外部切窗。
    spans = [(s['start'] / sr, s['end'] / sr)
             for s in get_speech_timestamps(audio, opt, sampling_rate=sr)]
    merged = []
    for st, en in spans:
        if merged and st <= merged[-1][1] + 0.05:
            merged[-1][1] = max(merged[-1][1], en)
        else:
            merged.append([st, en])

    # 合并句内短停顿；间隔过长或累计过长则另起一句。
    groups = []
    for st, en in merged:
        en = min(en, total)
        if en <= st:
            continue
        if groups and st - groups[-1]['end'] <= 0.45 and en - groups[-1]['start'] <= 8.0:
            groups[-1]['end'] = en
        else:
            groups.append({'start': st, 'end': en})

    rows = []
    for i, g in enumerate(groups):
        a = max(0.0, g['start'] - 0.10)
        b = min(total, g['end'] + 0.10)
        sub = audio[int(a * sr):int(b * sr)]
        if len(sub) < sr * 0.25:
            continue
        segs, _ = model.transcribe(
            sub, language=ASR_LANGUAGE, beam_size=5,
            vad_filter=False,  # 已由静音分割裁好，不再二次过滤
            condition_on_previous_text=False,
            no_speech_threshold=0.6,
            hallucination_silence_threshold=0.5)
        for s in segs:
            text = (s.text or '').strip()
            sa, sb = a + float(s.start), a + float(s.end)
            if not text or sb - sa < 0.30 or is_hallucination(text):
                continue
            rows.append({'start': round(sa, 2), 'end': round(sb, 2), 'ja': text})
        if i % 20 == 0 or i == len(groups) - 1:
            progress((i + 1) / max(1, len(groups)),
                     f'静音分割听写 {i+1}/{len(groups)} 段，{int(b)}s，累计 {len(rows)} 句')
    progress(1.0, f'静音分割听写完成，共 {len(rows)} 句')
    return rows


HALLU = ['ご視聴ありがとうございました', '人名を正確に聞き取ってください',
         'アニメ映画の台詞', 'アニメ作品の台詞', '日本のアニメ', 'ご清聴ありがとうございました',
         '字幕', '台詞です']
# 静音段常见的孤立套话：整句只有这句时判为幻觉，不影响正常对白中的感谢语。
HALLU_EXACT = re.compile(r'^(どうも)?ありがとうございました[。！？!]*$')


def is_hallucination(text):
    if not text:
        return True
    text = text.strip()
    for h in HALLU:
        if h in text:
            return True
    if HALLU_EXACT.match(text):
        return True
    return False
