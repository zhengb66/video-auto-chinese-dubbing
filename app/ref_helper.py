"""按台词时间切出参考音。

v1.8：参考音改用含背景声的原始音轨（audio_full.wav），不再用 demucs 分离人声。
分离人声有断口与静音碎片，CosyVoice 会把这种断裂节奏一起模仿，成品断续。
原始音轨虽带背景，但人声连续完整，克隆更稳；实测背景不会被复制进克隆音。
混音背景仍用 no_vocals.wav，两者互不影响。
"""
import os, subprocess


def prepare(meta, source, outdir, ffmpeg='ffmpeg'):
    """source: 含背景的原始音轨（audio_full.wav）。"""
    for i, x in enumerate(meta):
        a, b = x['start'], min(x['end'], x['start'] + 4.0)
        dst = os.path.join(outdir, f'ref_{i:04d}.wav')
        subprocess.run([ffmpeg, '-hide_banner', '-loglevel', 'error', '-y',
                        '-ss', f'{a:.3f}', '-t', f'{b-a:.3f}', '-i', source,
                        '-ac', '1', '-ar', '16000', dst], check=False)
