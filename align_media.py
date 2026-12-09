# -*- coding: utf-8 -*-
"""
音轨时间轴对齐工具（独立脚本，不接入主程序）

原理（v2，之前按台本剪广告段的方案是错的）：
  某些 MP4 的音频流被插入了「重复时间戳的包」——同一 PTS 上钉着
  800+ 个 AAC 包。PotPlayer 等播放器按时间戳播放，同一时刻只播一次，
  所以听不到插入的广告，音画同步；而 ffmpeg 默认按解码顺序线性展开，
  把这些包变成 18~19 秒 PCM，导致音轨比视频长出 74 秒、后续台词全部错位。

  修复：提取音轨时加 aresample=async=1，让 ffmpeg 也按时间戳折叠
  重复包，得到与播放器一致的时间轴。

用法（双击 音轨对齐.bat，或命令行）：
  python align_media.py                          # 默认处理 E:/mp4/罪恶都市.mp4
  python align_media.py <视频路径> [输出路径]
  python align_media.py --dry-run               # 只诊断，不写文件
  python align_media.py --probe-only            # 只提取对齐音轨为 wav，不封装 mp4

依赖：绿色版自带的 runtime/ffmpeg 与 runtime/python。
"""
import os, sys, subprocess, argparse, wave

ROOT = os.path.dirname(os.path.abspath(__file__))
FFMPEG = os.path.join(ROOT, 'runtime', 'ffmpeg', 'ffmpeg.exe')
FFPROBE = os.path.join(ROOT, 'runtime', 'ffmpeg', 'ffprobe.exe')

DEFAULT_VIDEO = r'E:\mp4\罪恶都市.mp4'
DEFAULT_OUT = r'E:\mp4\罪恶都市_对齐.mp4'

STEP = 1024.0 / 44100.0  # 一个 AAC 包的时长


def run(cmd, **kw):
    return subprocess.run(cmd, **kw)


def probe(video):
    """返回 (容器时长, 音频包数, 音频流时长, 采样率)。"""
    r = run([FFPROBE, '-v', 'error', '-show_entries',
             'format=duration:stream=codec_type,duration,nb_frames,sample_rate',
             '-of', 'json', video], capture_output=True, text=True)
    d = __import__('json').loads(r.stdout)
    vdur = float(d['format']['duration'])
    a = next((s for s in d['streams'] if s['codec_type'] == 'audio'), {})
    frames = int(a.get('nb_frames', 0))
    sr = int(a.get('sample_rate', 44100))
    adur = frames * STEP if frames else float(a.get('duration', vdur))
    return vdur, frames, adur, sr


def dup_packets(video):
    """找出重复时间戳的包，返回 [(段起PTS, 包数, 线性轴起点, 线性轴终点), ...]。"""
    cmd = [FFPROBE, '-v', 'error', '-select_streams', 'a:0',
           '-show_entries', 'packet=pts_time', '-of', 'csv=p=0', video]
    r = run(cmd, capture_output=True, text=True)
    pts = []
    for line in r.stdout.splitlines():
        p = line.strip().split(',')
        if p and p[0] not in ('N/A', ''):
            try:
                pts.append(float(p[0]))
            except ValueError:
                pass
    dup = [i for i in range(1, len(pts)) if pts[i] - pts[i-1] < STEP / 2]
    # 按解码序号连续段归并（重复包在解码序上也是连续的）
    segs = []
    for i in dup:
        if segs and i - segs[-1][1] <= 2:
            segs[-1][1] = i
            segs[-1][2] += 1
        else:
            segs.append([i, i, 1])
    return [(pts[s], n, s * STEP, e * STEP) for s, e, n in segs if n >= 50]


def wav_duration(path):
    w = wave.open(path)
    d = w.getnframes() / w.getframerate()
    w.close()
    return d


def fmt(t):
    h = int(t // 3600); m = int((t % 3600) // 60); s = t % 60
    return f'{h:02d}:{m:02d}:{s:05.2f}'


def main():
    ap = argparse.ArgumentParser(description='音轨对齐：按 PTS 折叠重复包（PotPlayer 行为）')
    ap.add_argument('video', nargs='?', default=DEFAULT_VIDEO)
    ap.add_argument('out', nargs='?', default=DEFAULT_OUT)
    ap.add_argument('--dry-run', action='store_true', help='只诊断，不写文件')
    ap.add_argument('--probe-only', action='store_true', help='只提取对齐音轨 wav，不封装 mp4')
    args = ap.parse_args()

    print('=' * 64)
    print('音轨时间轴对齐工具 v2（按 PTS 折叠重复包）')
    print('=' * 64)
    if not os.path.exists(args.video):
        print('错误：找不到视频：', args.video); return 1

    vdur, frames, adur, sr = probe(args.video)
    print(f'视频容器时长  : {fmt(vdur)}  ({vdur:.2f}s)')
    print(f'音轨线性时长  : {fmt(adur)}  ({adur:.2f}s)  <- ffmpeg 默认解码')
    print(f'音轨比视频长  : {adur - vdur:.2f}s')
    print(f'音频参数      : {sr}Hz, {frames} 个 AAC 包')

    print('\n正在扫描重复时间戳包...')
    segs = dup_packets(args.video)
    print(f'发现 {len(segs)} 处时间戳折叠点:')
    for pts, n, lin0, lin1 in segs:
        print(f'  PTS {fmt(pts)}: {n} 个包钉在同一时刻 '
              f'= {n*STEP:.2f}s（ffmpeg 会展开到线性轴 {fmt(lin0)}-{fmt(lin1)}）')
    print(f'累计折叠时长  : {sum(n*STEP for _,n,_,_ in segs):.2f}s')

    if args.dry_run:
        print('\n[dry-run] 仅诊断，未写文件。')
        return 0

    # 按时间戳重采样：ffmpeg 折叠重复包，得到与播放器一致的音轨
    wav = os.path.join(os.path.dirname(args.out) or '.',
                       os.path.splitext(os.path.basename(args.out))[0] + '_audio.wav')
    print(f'\n按 PTS 重新提取音轨 -> {wav}')
    cmd = [FFMPEG, '-hide_banner', '-loglevel', 'error', '-y', '-i', args.video,
           '-vn', '-af', 'aresample=async=1:first_pts=0',
           '-ac', '2', '-ar', str(sr), '-c:a', 'pcm_s16le', wav]
    run(cmd, check=True)
    wdur = wav_duration(wav)
    print(f'重采样音轨时长: {fmt(wdur)}  ({wdur:.2f}s)')
    print(f'与视频时长差  : {wdur - vdur:+.2f}s')

    if args.probe_only:
        print('\n[probe-only] 已生成对齐音轨 wav。')
        return 0

    # 用对齐音轨替换原音轨，视频流直接拷贝
    print(f'\n重新封装 -> {args.out}')
    cmd = [FFMPEG, '-hide_banner', '-loglevel', 'error', '-y',
           '-i', args.video, '-i', wav,
           '-map', '0:v:0', '-map', '1:a:0',
           '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k',
           '-shortest', args.out]
    run(cmd, check=True)

    ovdur, _, oadur, _ = probe(args.out)
    size = os.path.getsize(args.out) / 1024 / 1024
    print(f'\n完成：{args.out}')
    print(f'新文件视频时长: {fmt(ovdur)}  ({ovdur:.2f}s)')
    print(f'新文件音轨时长: {fmt(oadur)}  ({oadur:.2f}s)')
    print(f'文件大小      : {size:.1f} MB')
    print('\n请用播放器检查：广告是否不再出现、对白是否与画面对齐。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
