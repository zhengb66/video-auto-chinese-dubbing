"""自动配音流水线：视频 -> 中文克隆配音成片。
每一步通过 emit() 输出进度，供 GUI 读取。
"""
import os, sys, json, time, shutil, subprocess

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from device_helper import demucs_device

EMIT = print


# v1.2：听写策略变化后，旧台本/参考音/配音不能再复用，否则仍会出现整段吞对白。
# 模式串带版本号，保证升级后自动重新生成。
SCRIPT_MODE_VERSION = 'v6'

# 进度分配（当前默认流程：静音分割，无 OCR，合计 100%）
# 准备 2 | 提取音频 2~5 | 人声分离 5~20 | 日语听写 20~45
# 中文翻译 45~55 | 参考音 55~58 | 声音克隆 58~90 | 混音 90~98 | 完成 100
P_PREP = 2
P_AUDIO = (2, 5)
P_SEP = (5, 20)
P_ASR = (20, 45)
P_TRANS = (45, 55)
P_REF = (55, 58)
P_CLONE = (58, 90)
P_MIX = (90, 98)

# 台本模式串固定为 continuous_vN：OCR 已停用，保留函数名与返回值以兼容旧台本复用判定。
def script_mode():
    return 'continuous_' + SCRIPT_MODE_VERSION


def emit(step, pct, msg):
    EMIT(json.dumps({'step': step, 'pct': pct, 'msg': msg}, ensure_ascii=False), flush=True)


def run(cmd, **kw):
    return subprocess.run(cmd, **kw)


class Pipeline:
    def __init__(self, cfg, video, outdir, workdir):
        self.cfg = cfg
        self.video = video
        self.outdir = outdir
        self.work = workdir
        os.makedirs(self.work, exist_ok=True)
        os.makedirs(self.outdir, exist_ok=True)
        self.base = os.path.splitext(os.path.basename(video))[0]
        self.audio = os.path.join(self.work, 'audio_full.wav')
        self.voc = os.path.join(self.work, 'vocals.wav')
        self.meta = os.path.join(self.work, 'subs_meta.json')
        self.ref_dir = os.path.join(self.work, 'ref_vad')
        self.clone_dir = os.path.join(self.work, 'clone')

    def probe(self):
        r = run([self.cfg['ffprobe'], '-v', 'error', '-show_entries',
                 'format=duration:stream=codec_type,width,height', '-of',
                 'json', self.video], capture_output=True, text=True)
        d = json.loads(r.stdout)
        self.duration = float(d['format']['duration'])
        v = next((s for s in d['streams'] if s['codec_type'] == 'video'), {})
        self.w, self.h = v.get('width', 0), v.get('height', 0)
        emit('准备', P_PREP, f'视频时长 {self.duration:.1f}s，{self.w}×{self.h}')
        return self.duration

    def extract_audio(self):
        # 复用已提取的音轨，避免长片重新解码（约每分钟视频耗时数秒）
        if os.path.exists(self.audio) and os.path.getsize(self.audio) > 1024 * 1024:
            emit('提取音频', P_AUDIO[1], '复用已有音轨，跳过提取')
            return
        emit('提取音频', P_AUDIO[0] + 1, '从视频分离音轨')
        run([self.cfg['ffmpeg'], '-hide_banner', '-loglevel', 'error', '-y', '-i', self.video,
             '-vn', '-ac', '2', '-ar', '44100', '-c:a', 'pcm_s16le', self.audio], check=True)

    def separate(self):
        s0, s1 = P_SEP
        emit('人声分离', s0, '分离人声与背景声（首次较慢）')
        sep = os.path.join(self.work, 'sep')
        tmp = os.path.join(self.work, 'audio_input.wav')
        shutil.copy2(self.audio, tmp)
        src = os.path.join(sep, 'htdemucs', 'audio_input', 'vocals.wav')
        bed = os.path.join(sep, 'htdemucs', 'audio_input', 'no_vocals.wav')
        marker = os.path.join(sep, 'sep_done.json')

        # 复用已完成的分离结果：同一视频重新处理时不再重复跑 demucs。
        # 指纹用音频大小（提取参数固定，同一片源大小一致）。
        try:
            size = os.path.getsize(tmp)
            info = json.load(open(marker, encoding='utf-8')) if os.path.exists(marker) else {}
            if info.get('size') == size and os.path.exists(src) and os.path.exists(bed):
                emit('人声分离', s1, '复用已有分离结果，跳过分离')
                shutil.copy2(src, self.voc)
                self.bed = bed
                return
        except Exception:
            pass

        env = os.environ.copy()
        env['PATH'] = os.path.join(self.cfg['python_dir'], 'Lib', 'site-packages', 'torch', 'lib') + os.pathsep + env.get('PATH', '')
        # demucs 默认先请求 HuggingFace 的 htdemucs.yaml；离线时会重试 5 次空等约 80s。
        # 强制离线 + 本地 repo，直接使用包内 YAML 与权重，避免联网等待。
        env['HF_HUB_OFFLINE'] = '1'
        torch_home = self.cfg.get('torch_home') or ''
        repo = os.path.join(torch_home, 'hub', 'checkpoints') if torch_home else ''
        if torch_home and os.path.isdir(repo):
            env['TORCH_HOME'] = torch_home
        repo_ok = bool(repo and os.path.isfile(os.path.join(repo, 'htdemucs.yaml')) and
                       os.path.isfile(os.path.join(repo, '955717e8-8726e21a.th')))
        cmd = [self.cfg['demucs_python'], '-m', 'demucs', '--two-stems=vocals',
               '-d', demucs_device(), '-n', 'htdemucs']
        if repo_ok:
            cmd += ['--repo', repo]
        cmd += [tmp, '-o', sep]

        # demucs 输出被捕获，心跳线程每 15 秒汇报运行时长，避免误以为卡死。
        import threading
        stop_hb = threading.Event()
        def heartbeat():
            t0 = time.time()
            while not stop_hb.wait(15):
                el = int(time.time() - t0)
                emit('人声分离', min(s1, s0 + el // 60),
                     f'分离中 {el // 60}分{el % 60:02d}秒，长片需数分钟，请耐心等待')
        hb = threading.Thread(target=heartbeat, daemon=True)
        hb.start()
        try:
            r = run(cmd, capture_output=True, text=True, env=env)
        finally:
            stop_hb.set()

        if r.returncode != 0:
            err = (r.stderr or r.stdout or '').strip().splitlines()
            emit('人声分离', s1, '分离失败，退回原音轨：' + (err[-1][:160] if err else '未知错误'))
            shutil.copy2(self.audio, self.voc)
            self.bed = self.audio
            return
        shutil.copy2(src, self.voc)
        self.bed = bed
        try:
            json.dump({'size': os.path.getsize(tmp)}, open(marker, 'w', encoding='utf-8'))
        except Exception:
            pass

    def asr_vad(self):
        """静音分割模式：VAD 找人声段，逐段交给 Whisper。"""
        s0, s1 = P_ASR
        emit('日语听写', s0, '静音分割听写日语（VAD 定位人声）')
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from asr_helper import transcribe_vad
        rows = transcribe_vad(self.cfg, self.voc, self.duration,
                              lambda p, m: emit('日语听写', s0 + int(p * (s1 - s0)), m))
        return rows

    def translate(self, rows):
        s0, s1 = P_TRANS
        emit('中文翻译', s0, '启动本地翻译模型')
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from translate_helper import translate_rows
        out = translate_rows(self.cfg, rows, lambda p, m: emit('中文翻译', s0 + int(p * (s1 - s0)), m))
        json.dump(out, open(self.meta, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        try:
            json.dump({'mode': script_mode()},
                      open(os.path.join(self.work, 'subs_meta_mode.json'), 'w', encoding='utf-8'))
        except Exception:
            pass
        return out

    def asr_translate(self):
        """听写+翻译：已有台本则整段复用，直接进克隆阶段。"""
        mode = script_mode()
        flag = os.path.join(self.work, 'subs_meta_mode.json')
        if os.path.exists(self.meta) and os.path.getsize(self.meta) > 100:
            try:
                old_mode = json.load(open(flag, encoding='utf-8')).get('mode', 'continuous_v6')
            except Exception:
                old_mode = 'continuous_v6'
            if old_mode == mode:
                try:
                    meta = json.load(open(self.meta, encoding='utf-8'))
                    # 坏台本自愈：上次翻译失败时整批 cn 为空、_skip=True，若仍复用，
                    # 克隆阶段 todo=0 会「1 秒完成」且成片全是日语原声。
                    # 有效句（有中文且未 skip）为 0 时视为无效台本，强制重翻译。
                    valid = [x for x in meta if not x.get('_skip') and (x.get('cn') or '').strip()]
                    if meta and valid:
                        a1 = P_ASR[1]
                        t1 = P_TRANS[1]
                        emit('日语听写', a1, '复用已有听写结果，跳过语音识别')
                        emit('中文翻译', t1, f'复用已有翻译台本（{len(meta)} 句），跳过翻译')
                        return meta
                    if meta and not valid:
                        emit('中文翻译', P_TRANS[0],
                             f'已有台本 {len(meta)} 句但无有效译文，判定为失败台本，重新翻译')
                except Exception:
                    pass
        rows = self.asr_vad()
        return self.translate(rows)

    def prepare_refs(self, meta):
        # 复用已切好的参考音（ffmpeg 逐段切几百次也很慢）；模式切换后强制重切。
        mode = script_mode()
        ref_flag = os.path.join(self.ref_dir, 'ref_mode.json')
        try:
            old_ref = json.load(open(ref_flag, encoding='utf-8')).get('mode', 'continuous_v6')
        except Exception:
            old_ref = 'continuous_v6'
        valid = [i for i, x in enumerate(meta) if not x.get('_skip')]
        s0, s1 = P_REF
        if old_ref == mode and valid and all(os.path.exists(os.path.join(self.ref_dir, f'ref_{i:04d}.wav'))
                                             for i in valid):
            emit('参考音切分', s1, f'复用已有 {len(valid)} 段参考音，跳过切分')
            return
        emit('参考音切分', s0, '按台词切出原声参考（含背景的原始音轨）')
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from ref_helper import prepare
        os.makedirs(self.ref_dir, exist_ok=True)
        # v1.8：用含背景的原声而非分离人声，避免克隆模仿断裂节奏。
        prepare(meta, self.audio, self.ref_dir, self.cfg['ffmpeg'])
        try:
            json.dump({'mode': mode}, open(ref_flag, 'w', encoding='utf-8'))
        except Exception:
            pass
        emit('参考音切分', s1, f'{len(meta)} 段参考音就绪')

    def clone_voices(self, meta):
        s0, s1 = P_CLONE
        emit('声音克隆', s0, '逐句生成中文配音')
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from clone_helper import clone_all
        # 模式切换后句子索引全变，旧配音若续跑会张冠李戴：把旧目录改名保留，重新生成。
        mode = script_mode()
        clone_flag = os.path.join(self.clone_dir, 'clone_mode.json')
        try:
            old_mode = json.load(open(clone_flag, encoding='utf-8')).get('mode', 'continuous_v6')
        except Exception:
            old_mode = 'continuous_v6'
        if os.path.isdir(self.clone_dir) and old_mode != mode:
            bak = self.clone_dir + '_' + old_mode + '_bak'
            if os.path.exists(bak):
                bak = bak + '_' + str(int(time.time()))
            try:
                os.rename(self.clone_dir, bak)
                emit('声音克隆', s0, f'已隔离旧模式配音到 {os.path.basename(bak)}，按新模式重新生成')
            except Exception:
                pass
        os.makedirs(self.clone_dir, exist_ok=True)
        try:
            json.dump({'mode': mode}, open(clone_flag, 'w', encoding='utf-8'))
        except Exception:
            pass
        clone_all(self.cfg, meta, self.ref_dir, self.clone_dir,
                  lambda p, m: emit('声音克隆', s0 + int(p * (s1 - s0)), m))

    def mix(self, meta):
        s0, s1 = P_MIX
        emit('混音导出', s0, '合成原声底床与中文配音')
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from mix_helper import mix_all
        out = os.path.join(self.outdir, self.base + '_中文配音.mp4')
        mix_all(self.cfg, meta, self.clone_dir, self.bed, self.video, out, self.duration,
                lambda p, m: emit('混音导出', s0 + int(p * (s1 - s0)), m), vocals=self.voc)
        return out

    def run_all(self):
        self.probe()
        self.extract_audio()
        self.separate()
        meta = self.asr_translate()
        self.prepare_refs(meta)
        self.clone_voices(meta)
        out = self.mix(meta)
        emit('完成', 100, '成片已生成')
        print('OUTPUT=' + out, flush=True)
        return out
