"""混音并封装成片。

v1.8 改为逐句混音：每个句子（含其后的空隙）单独生成一个片段，
再按时间顺序拼接。这样每句有独立时间轴，便于定位/调整单句问题。

关键处理：
- 分界点取每句 start + 0 + total；片段之间不留缝、不重叠，拼接后总时间轴与原来一致。
- 配音比原句长时，尾音会跨到后续片段：后续片段把该配音按"从头偏移"重新引入，
  不会被 atrim 截断（不自动变速，超长句仍会压到下一句，但不丢字）。
- 翻译失败的句子从人声轨切原声，按绝对时间放回，逻辑与配音一致。
"""
import os, glob, subprocess, wave


def _wav_dur(path):
    """读取 wav 时长（秒）。失败返回 0。"""
    try:
        w = wave.open(path, 'rb')
        d = w.getnframes() / float(w.getframerate())
        w.close()
        return d
    except Exception:
        return 0.0


def _cleanup(segdir):
    """清掉本模块上次生成的片段，避免旧文件混入拼接列表。"""
    for pat in ('seg_*.wav', 'orig_*.wav', 'list.txt', 'mixed.m4a'):
        for p in glob.glob(os.path.join(segdir, pat)):
            try:
                os.remove(p)
            except Exception:
                pass


def mix_all(cfg, meta, clone_dir, bed, video, out, total, progress, vocals=None):
    """逐句混音。vocals 为分离人声轨，用于翻译失败句保留原声。"""
    segdir = os.path.join(os.path.dirname(out), '_mix_segs')
    os.makedirs(segdir, exist_ok=True)
    _cleanup(segdir)

    # 预读每句配音时长
    cdur = {}
    for i, x in enumerate(meta):
        wav = os.path.join(clone_dir, f'line_{i:04d}.wav')
        if os.path.exists(wav):
            cdur[i] = _wav_dur(wav)

    # 分界点：0、每句起点、片尾
    points = sorted({0.0, float(total)} |
                    {round(max(0.0, min(float(total), float(x['start']))), 3) for x in meta})
    nseg = len(points) - 1
    segs = []

    for si in range(nseg):
        t0, t1 = points[si], points[si + 1]
        if t1 - t0 < 0.01:
            continue

        cmd = [cfg['ffmpeg'], '-hide_banner', '-loglevel', 'error', '-y',
               '-ss', f'{t0:.3f}', '-t', f'{t1-t0:.3f}', '-i', bed]
        clones = []   # (wav, lead, delay)  lead=从配音开头跳过；delay=句内延迟
        origs = []    # (tmp, delay)
        ducks = []    # 绝对时间上的压低背景区间

        for j, x in enumerate(meta):
            st = float(x['start'])
            en = float(x['end'])
            wav = os.path.join(clone_dir, f'line_{j:04d}.wav')

            # 中文配音：起点落在片段内，或上一句的尾音跨进本片段
            if x.get('cn') and j in cdur:
                cd = cdur[j]
                if st < t1 and st + cd > t0 and os.path.exists(wav):
                    lead = max(0.0, t0 - st)
                    delay = max(0.0, st - t0)
                    cmd += ['-ss', f'{lead:.3f}', '-i', wav]
                    clones.append((wav, lead, delay))
                    s = max(t0, st - 0.08)
                    e = min(t1, st + cd + 0.10)
                    if e > s:
                        ducks.append((s - t0, e - t0))

            # 翻译失败：从人声轨按绝对时间切原声
            elif vocals and os.path.exists(vocals) and not x.get('cn'):
                a = max(0.0, st - 0.05)
                b = min(float(total), en + 0.05)
                aa, bb = max(t0, a), min(t1, b)
                if bb - aa >= 0.02:
                    tmp = os.path.join(segdir, f'orig_{j:04d}_{si:04d}.wav')
                    subprocess.run([cfg['ffmpeg'], '-hide_banner', '-loglevel', 'error', '-y',
                                    '-ss', f'{aa:.3f}', '-t', f'{bb-aa:.3f}', '-i', vocals,
                                    '-ac', '2', '-ar', '44100', tmp], check=False)
                    if os.path.exists(tmp):
                        cmd += ['-ss', '0', '-i', tmp]
                        origs.append((tmp, aa - t0))

        parts = ['[0:a]aresample=44100,volume=0.95[bed]']
        vol = '*'.join(f'if(between(t,{s:.3f},{e:.3f}),0.05,1)' for s, e in ducks) or '1'
        parts.append(f"[0:a]aresample=44100,volume='{vol}':eval=frame[duck]")
        labels = '[bed][duck]'
        for k, (_, _, delay) in enumerate(clones):
            parts.append(f'[{k+1}:a]aresample=44100,adelay={int(round(delay*1000))}|{int(round(delay*1000))},volume=1.2[a{k}]')
            labels += f'[a{k}]'
        base = 1 + len(clones)
        for k, (_, delay) in enumerate(origs):
            parts.append(f'[{base+k}:a]aresample=44100,adelay={int(round(delay*1000))}|{int(round(delay*1000))},volume=1.0[o{k}]')
            labels += f'[o{k}]'
        n = 2 + len(clones) + len(origs)
        parts.append(f'{labels}amix=inputs={n}:duration=first:normalize=0,'
                     f'alimiter=limit=0.9,atrim=0:{t1-t0:.3f}[out]')

        seg = os.path.abspath(os.path.join(segdir, f'seg_{si:04d}.wav'))
        cmd += ['-filter_complex', ';'.join(parts), '-map', '[out]', '-c:a', 'pcm_s16le', seg]
        subprocess.run(cmd, check=False)
        segs.append(seg)
        progress((si + 1) / max(1, nseg), f'逐句混音 {si+1}/{nseg}，{int(t1)}s')

    lst = os.path.abspath(os.path.join(segdir, 'list.txt'))
    with open(lst, 'w', encoding='utf-8') as f:
        for s in segs:
            f.write(f"file '{s}'\n")
    mixed = os.path.abspath(os.path.join(segdir, 'mixed.m4a'))
    subprocess.run([cfg['ffmpeg'], '-hide_banner', '-loglevel', 'error', '-y', '-f', 'concat',
                    '-safe', '0', '-i', lst, '-c:a', 'aac', '-b:a', '192k', mixed], check=True)
    subprocess.run([cfg['ffmpeg'], '-hide_banner', '-loglevel', 'error', '-y', '-i', video,
                    '-i', mixed, '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'libx264',
                    '-preset', 'veryfast', '-crf', '22', '-pix_fmt', 'yuv420p',
                    '-c:a', 'aac', '-b:a', '192k', '-shortest', out], check=True)
