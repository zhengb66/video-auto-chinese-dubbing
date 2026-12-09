"""自动配音工具图形界面。"""
import os, sys, json, threading, queue, subprocess
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

APP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APP)
import config, checker, model_prompt, device_helper

CFG = config.load()

_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000) if os.name == 'nt' else 0


def kill_tree(pid):
    """强制终止进程及其全部子孙进程（ffmpeg / llama-server / 克隆 worker 等）。"""
    if not pid:
        return
    if os.name == 'nt':
        try:
            subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=_NO_WINDOW, timeout=15)
        except Exception:
            pass
    else:
        try:
            os.kill(pid, 15)
        except Exception:
            pass


class App:
    def __init__(self, root):
        self.root = root
        self.root.title('视频自动中文配音工具  v1.8')
        self.root.geometry('1100x760+350+40')
        self.queue = queue.Queue()
        self.files = []
        self.running = False
        self.stop_flag = threading.Event()
        self.proc = None
        self.build()

    def build(self):
        top = ttk.Frame(self.root, padding=10)
        top.pack(fill='x')
        ttk.Button(top, text='＋ 添加视频文件', command=self.add_files).pack(side='left')
        ttk.Button(top, text='移除选中', command=self.remove_selected).pack(side='left', padx=6)
        ttk.Button(top, text='清空列表', command=self.clear_files).pack(side='left')
        self.action = ttk.Button(top, text='开始处理', command=self.start)
        self.action.pack(side='right')
        ttk.Button(top, text='设置', command=self.open_settings).pack(side='right', padx=6)
        self.status = ttk.Label(top, text='就绪', foreground='#0a6')
        self.status.pack(side='right', padx=12)

        bottom = ttk.Frame(self.root, padding=10)
        bottom.pack(fill='x', side='bottom')
        ttk.Label(bottom, text='强烈建议使用6G以上的Nvidia卡，需下载模型总容量高达16G',
                  foreground='#c00').pack(anchor='w')
        self.step = ttk.Label(bottom, text='当前步骤：—')
        self.step.pack(anchor='w')
        self.device_label = ttk.Label(bottom, text='设备：' + device_helper.summary(),
                                      foreground='#46a')
        self.device_label.pack(anchor='w')
        self.pbar = ttk.Progressbar(bottom, mode='determinate', maximum=100)
        self.pbar.pack(fill='x', pady=5)
        self.log = tk.Text(bottom, height=8, wrap='none')
        self.log.pack(fill='x')

        mid = ttk.Frame(self.root, padding=(10, 0))
        mid.pack(fill='both', expand=True)
        mid.columnconfigure(0, weight=1, uniform='panels', minsize=0)   # 左 1/3
        mid.columnconfigure(1, weight=2, uniform='panels', minsize=0)   # 右 2/3
        mid.rowconfigure(0, weight=1)

        left = ttk.LabelFrame(mid, text='待处理文件', padding=6)
        left.grid(row=0, column=0, sticky='nsew', padx=(0, 6))
        self.tree = ttk.Treeview(left, columns=('file', 'state'), show='headings', height=14)
        self.tree.heading('file', text='文件路径')
        self.tree.heading('state', text='状态')
        self.tree.column('file', width=200, stretch=True)
        self.tree.column('state', width=80, stretch=False)
        sb = ttk.Scrollbar(left, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side='left', fill='both', expand=True)
        sb.pack(side='right', fill='y')

        right = ttk.LabelFrame(mid, text='当前画面', padding=6)
        right.grid(row=0, column=1, sticky='nsew')
        right.columnconfigure(0, weight=1)
        right.rowconfigure(0, weight=1)
        tk.Label(right, background='#222', text='处理进度请看下方日志与进度条',
                 foreground='#aaa').grid(row=0, column=0, sticky='nsew')

    def open_settings(self):
        """模型下载提示词对话框：可编辑，点复制后写剪贴板并关闭。"""
        dlg = tk.Toplevel(self.root)
        dlg.title('设置 — 模型与运行库下载提示词')
        dlg.geometry('820x640')
        dlg.transient(self.root)
        ttk.Label(dlg, text='复制下面的提示词，粘贴到 WorkBuddy 对话即可下载模型与 torch 运行库到本机安装目录。',
                  padding=(10, 8)).pack(anchor='w')
        box = ttk.Frame(dlg, padding=(10, 0))
        box.pack(fill='both', expand=True)
        text = tk.Text(box, wrap='word', height=28)
        text.insert('1.0', model_prompt.build_prompt())
        sb = ttk.Scrollbar(box, orient='vertical', command=text.yview)
        text.configure(yscrollcommand=sb.set)
        text.pack(side='left', fill='both', expand=True)
        sb.pack(side='right', fill='y')

        bar = ttk.Frame(dlg, padding=10)
        bar.pack(fill='x')
        def copy_close():
            self.root.clipboard_clear()
            self.root.clipboard_append(text.get('1.0', 'end-1c'))
            self.root.update_idletasks()
            dlg.destroy()
            self.status.config(text='提示词已复制，请粘贴到 WorkBuddy', foreground='#0a6')
        ttk.Button(bar, text='复制', command=copy_close).pack(side='right')
        ttk.Button(bar, text='取消', command=dlg.destroy).pack(side='right', padx=6)

    def add_files(self):
        paths = filedialog.askopenfilenames(filetypes=[
            ('视频文件', '*.mp4 *.mkv *.avi *.rm *.rmvb *.ts *.mov *.wmv *.flv'),
            ('所有文件', '*.*')])
        for p in paths:
            if p not in self.files:
                self.files.append(p)
                self.tree.insert('', 'end', values=(p, '等待'))
        self.status.config(text=f'{len(self.files)} 个文件')

    def remove_selected(self):
        for item in self.tree.selection():
            p = self.tree.item(item, 'values')[0]
            if p in self.files:
                self.files.remove(p)
            self.tree.delete(item)

    def clear_files(self):
        self.files.clear()
        for item in self.tree.get_children():
            self.tree.delete(item)

    def missing_models(self):
        miss = []
        py_dir = os.path.dirname(CFG.get('python', ''))
        checks = [
            ('CosyVoice3-0.5B', CFG.get('model_cosyvoice', '')),
            ('faster-whisper-large-v3-turbo', CFG.get('model_whisper', '')),
            ('Qwen2.5-7B-Instruct-Q4_K_M.gguf', CFG.get('model_qwen', '')),
            ('demucs 权重', os.path.join(CFG['torch_home'],
                                        'hub', 'checkpoints', '955717e8-8726e21a.th')
             if CFG.get('torch_home') else ''),
            ('torch 2.14.1+cu126 运行库',
             os.path.join(py_dir, 'Lib', 'site-packages', 'torch', '__init__.py')),
        ]
        for label, p in checks:
            if not p or not os.path.exists(p):
                miss.append(label)
        return miss

    def start(self):
        if self.running:
            return
        if not self.files:
            messagebox.showwarning('提示', '请先添加视频文件')
            return
        ok, rows = checker.check(os.path.splitdrive(self.files[0])[0] + '\\')
        if not ok:
            bad = '\n'.join(f"• {r['name']}：{r['value']}（要求 {r['need']}）"
                            for r in rows if not r['ok'])
            messagebox.showerror('配置不足', '本机配置不满足要求，无法运行：\n\n' + bad)
            return
        missing = self.missing_models()
        if missing:
            messagebox.showerror('缺少模型/依赖',
                '以下模型/权重/运行库不存在：\n' + '\n'.join('• ' + x for x in missing) +
                '\n\n请点击顶部「设置」按钮，复制提示词到 WorkBuddy 下载。')
            return
        self.running = True
        self.stop_flag.clear()
        try:
            while True:
                self.queue.get_nowait()
        except queue.Empty:
            pass
        self.proc = None
        self.action.config(text='停止', command=self.stop)
        self.status.config(text='处理中…', foreground='#c60')
        self.log.insert('end', '=== 开始处理 ===\n')
        self.log.see('end')
        threading.Thread(target=self.worker, daemon=True).start()
        self.root.after(150, self.pump)

    def stop(self):
        """强行中断：结束整棵进程树，并把按钮恢复为「开始处理」。"""
        if not self.running:
            return
        self.stop_flag.set()
        self.action.config(text='停止中…', state='disabled')
        self.status.config(text='正在中断…', foreground='#b00')
        self.log.insert('end', '\n[用户停止] 正在终止所有相关进程…\n')
        self.log.see('end')
        self.root.update_idletasks()
        # 结束当前 run_one.py 及其子进程（ffmpeg / llama-server / 克隆 worker）
        proc = self.proc
        if proc is not None and proc.poll() is None:
            kill_tree(proc.pid)
        # 没在等 queue 的场合也把界面恢复（worker 会再推一次 stopped，幂等）
        self.queue.put({'type': 'stopped'})

    def worker(self):
        try:
            for idx, path in enumerate(list(self.files)):
                if self.stop_flag.is_set():
                    break
                self.queue.put({'type': 'file_start', 'idx': idx, 'path': path})
                work = os.path.join(CFG['output_dir'], '_work', os.path.splitext(os.path.basename(path))[0])
                os.makedirs(work, exist_ok=True)
                cmd = [CFG['python'], os.path.join(APP, 'run_one.py'), path, CFG['output_dir'], work,
                       os.path.join(APP, 'settings.json')]
                env = os.environ.copy()
                env['PYTHONDONTWRITEBYTECODE'] = '1'
                env['PYTHONIOENCODING'] = 'utf-8'
                env['PYTHONUTF8'] = '1'
                self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                             text=True, encoding='utf-8', errors='replace', env=env,
                                             creationflags=_NO_WINDOW)
                for line in self.proc.stdout:
                    if self.stop_flag.is_set():
                        break
                    line = line.rstrip()
                    if line.startswith('{'):
                        try:
                            d = json.loads(line)
                            d['type'] = 'progress'
                            self.queue.put(d)
                        except Exception:
                            self.queue.put({'type': 'log', 'text': line})
                    elif line.startswith('OUTPUT='):
                        self.queue.put({'type': 'file_done', 'idx': idx, 'out': line[7:]})
                    else:
                        self.queue.put({'type': 'log', 'text': line})
                if self.stop_flag.is_set():
                    if self.proc.poll() is None:
                        kill_tree(self.proc.pid)
                    self.proc.wait()
                    break
                self.proc.wait()
            if self.stop_flag.is_set():
                self.queue.put({'type': 'stopped'})
            else:
                self.queue.put({'type': 'all_done'})
        except Exception as e:
            self.queue.put({'type': 'log', 'text': '[错误] ' + str(e)})
            self.queue.put({'type': 'all_done'})

    def pump(self):
        try:
            while True:
                msg = self.queue.get_nowait()
                self.handle(msg)
        except queue.Empty:
            pass
        if self.running:
            self.root.after(150, self.pump)

    def handle(self, m):
        t = m.get('type')
        if t == 'file_start':
            for c in self.tree.get_children():
                if self.tree.item(c, 'values')[0] == m['path']:
                    self.tree.set(c, 'state', '处理中')
            self.status.config(text='处理中…')
        elif t == 'progress':
            self.step.config(text='当前步骤：' + m.get('step', '') + '  ' + m.get('msg', ''))
            self.pbar['value'] = m.get('pct', 0)
            self.log.insert('end', m.get('msg', '') + '\n')
            self.log.see('end')
        elif t == 'file_done':
            for c in self.tree.get_children():
                if self.tree.item(c, 'values')[0] == self.files[m['idx']]:
                    self.tree.set(c, 'state', '完成')
            self.log.insert('end', '输出：' + m['out'] + '\n\n')
        elif t == 'log':
            self.log.insert('end', m['text'] + '\n')
            self.log.see('end')
        elif t == 'stopped':
            if not self.running:
                return
            self.running = False
            self.action.config(text='开始处理', command=self.start, state='normal')
            self.status.config(text='已停止', foreground='#b00')
            self.step.config(text='当前步骤：已停止')
            self.pbar['value'] = 0
            self.log.insert('end', '[停止] 已终止相关进程，可重新开始。\n')
            self.log.see('end')
        elif t == 'all_done':
            self.running = False
            self.action.config(text='开始处理', command=self.start, state='normal')
            self.status.config(text='全部完成', foreground='#0a6')
            self.step.config(text='当前步骤：全部完成')
            messagebox.showinfo('完成', '所有视频处理完毕')


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == '__main__':
    main()
