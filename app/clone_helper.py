"""CosyVoice3 跨语种声音克隆：模型只加载一次，批量逐句生成。"""
import os, subprocess, json


def clone_all(cfg, meta, refdir, outdir, progress):
    """批量克隆。进度通过 progress(pct, msg) 回报。"""
    app = os.path.dirname(os.path.abspath(__file__))
    script = os.path.join(app, 'clone_batch_worker.py')
    meta_file = os.path.join(outdir, '_clone_meta.json')
    with open(meta_file, 'w', encoding='utf-8') as f:
        json.dump(meta, f, ensure_ascii=False)

    env = os.environ.copy()
    env['PATH'] = os.path.join(cfg['python_dir'], 'Lib', 'site-packages', 'torch', 'lib') + os.pathsep + env.get('PATH', '')
    env['PYTHONIOENCODING'] = 'utf-8'
    env['PYTHONUTF8'] = '1'
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000) if os.name == 'nt' else 0

    p = subprocess.Popen(
        [cfg['python'], script, meta_file, cfg['model_cosyvoice'], refdir, outdir],
        cwd=os.path.dirname(app), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding='utf-8', errors='replace', bufsize=1,
        creationflags=flags)

    failed = []
    for line in p.stdout:
        line = line.rstrip()
        if line.startswith('MODEL_LOAD='):
            progress(0.0, '模型已加载 ' + line.split('=', 1)[1] + 's，开始逐句生成')
        elif line.startswith('PROGRESS='):
            try:
                d = json.loads(line[9:].strip())
                if not d.get('ok', True) and not d.get('skip'):
                    failed.append(d['i'])
                if d['k'] % 5 == 0 or d['k'] == d['n']:
                    progress(d['k'] / d['n'],
                             f'克隆 {d["k"]}/{d["n"]}' + (f'（失败 {len(failed)}）' if failed else ''))
            except Exception:
                pass
        elif line.startswith('ALL DONE'):
            break
    p.wait()
    if p.returncode != 0:
        raise RuntimeError(f'声音克隆进程异常退出（返回码 {p.returncode}），失败 {len(failed)} 句')
    progress(1.0, f'克隆完成，共 {len(failed)} 句失败' if failed else '克隆完成')
