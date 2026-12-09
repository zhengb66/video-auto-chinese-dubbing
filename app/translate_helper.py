"""用本地 llama-server 翻译日语台词。含去重、失败重试与中文校验。"""
import os, json, re, time, urllib.request, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from device_helper import llama_gpu_modes

# 术语表从 settings.json 的 glossary 读取，默认空，避免把某部片的人名注入其他片子。

# v1.4：不再按窗口时长截断译文。让翻译完整，播放速度保持 CosyVoice 自然语速。
# 旧版按 4.5 字/秒限字会把「我的东西就是你的」截成「我的东西就是」，语义缺失。
def dedup_cn(text):
    """去掉翻译残留的重复候选（X|X）与同一句内重复的短句。"""
    text = (text or '').strip()
    if not text:
        return ''
    # 竖线候选：模型常把重复/多个候选写在 | 两侧，取第一段
    if '|' in text:
        segs = [s.strip() for s in text.split('|') if s.strip()]
        text = segs[0] if segs else ''
    # 按句末标点切分，全局去重（保留首次出现顺序）
    parts = re.split(r'(?<=[。！？!?])', text)
    out, seen = [], set()
    for p in parts:
        key = re.sub(r'[。！？!?，,、\s]', '', p)
        if len(key) >= 2:
            if key in seen:
                continue
            seen.add(key)
        out.append(p)
    return ''.join(out)


# 翻译失败的兜底特征：命中任一则视为没翻译成功，置空让该句保留原声。
# 包括 Whisper 提示语复述的套话变体，以及模型直接照抄的日语原文。
BAD_CN = ['感谢观看', '感谢收看', '谢谢观看', '请准确听', '请准确听清',
          '动画电影的台词', '动画作品的台词', '日本动画的台词', '日本动画作品的台词',
          '这是日本动画', '这是日本动',
          # 术语表里的角色名/提示语被模型当成台词输出
          '莱因哈特制作了动画', '莱因哈特是日本', '日本的动画作品', '这是日本的动画',
          '动画作品的']
KANA = re.compile(r'[\u3040-\u30ff]')  # 平假名/片假名：中文译文不应含
CJK = re.compile(r'[\u4e00-\u9fff]')   # 汉字：译文必须含中文，纯英文视为失败


def clean_cn(text, x):
    """翻译结果后处理：去重 -> 过滤套话/日语残留（失败则置空保留原声）。"""
    cn = dedup_cn(text)
    if any(h in cn for h in BAD_CN):
        return ''
    # 模型没翻译、直接复述日语原文 → 判为失败，静音中文、保留原声
    if KANA.search(cn):
        return ''
    return cn.strip()


def usable_cn(text, x):
    """译文能否用于配音：无套话/日语残留，且必须含中文字符。

    健壮性修复：纯英文输出（如「匂いだよ」→「smell it」）过去会被当成有效译文，
    现在判为失败并触发重试，避免中文配音念出英文。
    """
    cn = clean_cn(text, x)
    if not cn or not CJK.search(cn):
        return ''
    return cn


def start_server(cfg):
    api = 'http://127.0.0.1:8080/health'
    try:
        urllib.request.urlopen(api, timeout=2)
        return None
    except Exception:
        pass
    env = os.environ.copy()
    env['PATH'] = cfg['llama_dir'] + os.pathsep + env.get('PATH', '')
    base = [cfg['llama_exe'], '-m', cfg['model_qwen'], '--host', '127.0.0.1',
            '--port', '8080', '-c', '8192', '--parallel', '4', '-t', '8']
    last = None
    # NVIDIA→CUDA；AMD→Vulkan（llama 包内自带 ggml-vulkan.dll）；失败再退 CPU。
    # 启动日志写入 output/_llama_server.log 而非 DEVNULL，便于确认实际后端
    # （此前 --device Vulkan 参数错误且被 DEVNULL 掩盖，一直静默回退 CPU）。
    log_dir = os.path.join(os.path.dirname(cfg.get('llama_exe', '')), '..')
    log_path = os.path.join(cfg.get('output_dir', log_dir), '_llama_server.log')
    try:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        logf = open(log_path, 'w', encoding='utf-8', errors='replace')
    except Exception:
        logf = subprocess.DEVNULL
    for extra in llama_gpu_modes():
        last = subprocess.Popen(base + extra, cwd=cfg['llama_dir'], env=env,
                                stdout=logf, stderr=subprocess.STDOUT)
        # 低配机器 CPU 加载 7B 模型可能超过 1 分钟，放宽到 180 秒避免误判启动失败。
        for _ in range(180):
            if last.poll() is not None:
                break
            try:
                urllib.request.urlopen(api, timeout=2)
                return last
            except Exception:
                time.sleep(1)
        try:
            last.terminate()
        except Exception:
            pass
    try:
        logf.close()
    except Exception:
        pass
    # 启动失败时把 llama 日志尾部打到界面，便于定位缺 DLL / 指令集等问题。
    # 以往只报「llama-server 未运行」，看不到真正原因（曾因此漏过 --device 参数错误）。
    if last is not None and last.poll() is not None:
        try:
            with open(log_path, 'r', encoding='utf-8', errors='replace') as f:
                tail = f.read()[-1500:]
            print('[翻译] llama-server 启动失败，日志：\n' + tail, flush=True)
        except Exception:
            pass
    return last


def _server_alive():
    try:
        urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=2)
        return True
    except Exception:
        return False


def _ask(prompt, max_tokens=4000, timeout=600):
    """向本地 llama-server 发一次 chat 请求，返回模型文本。"""
    if not _server_alive():
        raise RuntimeError('llama-server 未运行')
    body = json.dumps({'model': 'qwen',
                       'messages': [{'role': 'user', 'content': prompt}],
                       'temperature': 0.2, 'max_tokens': max_tokens,
                       'stream': False}).encode()
    req = urllib.request.Request('http://127.0.0.1:8080/v1/chat/completions', data=body,
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())['choices'][0]['message']['content']


def _parse_numbered(ans, n, chunk=None):
    """解析「编号|中文」逐行输出，编号越界或重复则忽略。

    健壮性修复：模型常照抄输入格式，输出「编号|日语|中文」三列。旧版把整行第二列
    当译文，里面混着日语假名，被 clean_cn 全部判失败 → 整批 15 句丢失。
    现在识别出被照抄的日语列并跳过，取后面的中文列。
    """
    got = {}
    for line in (ans or '').splitlines():
        m = re.match(r'^\s*(\d+)\s*[|｜]\s*(.*?)\s*$', line)
        if m:
            k = int(m.group(1))
            if 0 <= k < n and k not in got:
                v = m.group(2).strip()
                parts = [p.strip() for p in re.split(r'\s*[|｜]\s*', v) if p.strip()]
                if len(parts) >= 2:
                    ja = ''
                    if chunk is not None and k < len(chunk):
                        ja = (chunk[k].get('ja') or '').strip()
                    copied_ja = bool(ja) and (parts[0] == ja or (len(ja) >= 4 and parts[0] in ja))
                    if copied_ja or KANA.search(parts[0]):
                        # 第一列是照抄的日语：取后面第一个不含假名且含汉字的列
                        for p in parts[1:]:
                            if p and not KANA.search(p) and CJK.search(p):
                                v = p
                                break
                        else:
                            v = parts[-1]
                got[k] = v
    return got


def _prompt_for(chunk, glossary, strict=False):
    """批量提示词。strict=True 用于解析失败后的重试，强化格式约束。"""
    lines = '\n'.join(f'{j}|{x["ja"]}' for j, x in enumerate(chunk))
    if strict:
        rule = ('严格按格式输出，不得违反：\n'
                '- 每行一条，格式必须是"编号|中文台词"，只有两列，编号与输入完全一致（从 0 开始）；\n'
                '- 不要把输入里的日语列也抄进输出（不得输出"编号|日语|中文"三列）；\n'
                '- 只输出中文台词本身，不要输出日语、英文、解释、前言或后记；\n'
                '- 某句无法翻译时也要输出编号，中文部分留空。')
    else:
        rule = ('只输出"编号|中文"两列，一行一条，不合并不遗漏；'
                '不要把输入的日语列抄进输出。'
                '只输出中文台词本身：不要照抄日语原文，不要写"这是日本动画的台词"之类说明文字。')
    return f'''把电影台词翻译成中文配音口语。输入：编号|台词（日语为主，可能夹韩语/英语）。
{rule}
{('人名按术语表：' + glossary) if glossary else '人名按发音音译。'}
完整翻译每句意思，不要为配合时长而删减内容；同一句内不要重复同一个词或短句。
若无对白或只有"ご視聴ありがとうございました"等套话则输出空。
---台词---
{lines}
---翻译---
'''


def _single_prompt(x, glossary):
    return f'''把下面这句电影台词翻译成中文配音口语。只输出中文台词本身，不要编号、引号、解释或原文。
{('人名按术语表：' + glossary) if glossary else '人名按发音音译。'}
完整翻译，不要为配合时长删减内容。
原文：{x["ja"]}
中文：'''


def _single_cn(ans):
    """单句兜底：兼容模型返回「0|中文」或直接返回中文。"""
    s = (ans or '').strip()
    m = re.match(r'^\s*\d+\s*[|｜]\s*(.*?)\s*$', s)
    if m:
        s = m.group(1).strip()
    return s


def translate_rows(cfg, rows, progress):
    """翻译全部台词。三级容错：批量 → 严格格式重试 → 逐句兜底。

    健壮性修复：过去整批解析失败会静默丢弃 15 句（金田一 630-644 全空），
    现在失败句会逐级重试，仍失败才保留日语原声。
    """
    proc = start_server(cfg)
    out = []
    glossary = cfg.get('glossary', '') or ''
    BATCH = 15
    for bi in range(0, len(rows), BATCH):
        chunk = rows[bi:bi + BATCH]
        got = {}
        # 第 1 次：正常批量翻译（保留上下文连贯与速度）
        try:
            got = _parse_numbered(_ask(_prompt_for(chunk, glossary)), len(chunk), chunk)
        except Exception as e:
            print(f'[翻译] 批次 {bi//BATCH} 请求失败: {type(e).__name__}: {e}', flush=True)

        bad = [j for j in range(len(chunk)) if not usable_cn(got.get(j, ''), chunk[j])]
        # 第 2 次：严格格式提示，只重发失败句（同批上下文，人名/语气仍连贯）
        if bad:
            retry = [chunk[j] for j in bad]
            try:
                got2 = _parse_numbered(
                    _ask(_prompt_for(retry, glossary, strict=True), max_tokens=2000),
                    len(retry), retry)
                for k, j in enumerate(bad):
                    cn = usable_cn(got2.get(k, ''), retry[k])
                    if cn:
                        got[j] = cn
            except Exception as e:
                print(f'[翻译] 批次 {bi//BATCH} 严格重试失败: {type(e).__name__}: {e}', flush=True)

        # 第 3 次：逐句兜底，只处理仍失败的句子
        bad = [j for j in range(len(chunk)) if not usable_cn(got.get(j, ''), chunk[j])]
        if bad:
            progress((bi + len(chunk)) / len(rows),
                     f'翻译 {bi+len(chunk)}/{len(rows)}（兜底 {len(bad)} 句）')
            for j in bad:
                x = chunk[j]
                try:
                    ans = _ask(_single_prompt(x, glossary), max_tokens=256, timeout=120)
                    cn = usable_cn(_single_cn(ans), x)
                    if cn:
                        got[j] = cn
                except Exception as e:
                    print(f'[翻译] 第 {bi+j} 句兜底失败: {type(e).__name__}: {e}', flush=True)

        for j, x in enumerate(chunk):
            cn = usable_cn(got.get(j, ''), x)
            out.append({'start': x['start'], 'end': x['end'], 'cn': cn,
                        'jp': x['ja'], '_skip': not bool(cn)})
        progress((bi + len(chunk)) / len(rows), f'翻译 {bi+len(chunk)}/{len(rows)}')
    if proc:
        proc.terminate()
    return out
