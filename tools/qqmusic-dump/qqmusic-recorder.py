#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
qqmusic-recorder.py —— QQ音乐录音器 GUI（Frida hook，样式参考 SuzerainGUI）
================================================================
功能：
  · 无损抓 PCM（在线/离线）
  · 自动识别歌名（OGG 标签 → 文件名）
  · 切歌自动分文件（vf 变化检测）
  · 虚拟时钟加速（实验性，hook GetTickCount 快进播放器时间）
依赖：frida
打包：pyinstaller --onefile --windowed --add-data "_hook_js.txt;." qqmusic-recorder.py
"""
import os
import queue
import re
import struct
import subprocess
import sys
import threading
import time

# 修复 frida 临时目录（PyInstaller 环境 / %TEMP% 受限时 frida 创建注入目录失败）
_FRIDA_TMP = r'D:\Temp'
try:
    os.makedirs(_FRIDA_TMP, exist_ok=True)
    os.environ['TEMP'] = _FRIDA_TMP
    os.environ['TMP'] = _FRIDA_TMP
    import tempfile
    tempfile.tempdir = _FRIDA_TMP
except Exception:
    pass

import tkinter as tk
from tkinter import ttk, messagebox, filedialog

try:
    import frida
except ImportError:
    import tkinter.messagebox as mb
    root = tk.Tk(); root.withdraw()
    mb.showerror('缺少 frida', '请先安装:\nD:\\Python\\python.exe -m pip install frida frida-tools')
    sys.exit(1)

APP_VER = 'v1.1'


def res_path(name):
    base = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_OUT = 'D:/Music/qqmusic-dump/wav'
JS = open(res_path('_hook_js.txt'), 'r', encoding='utf-8').read()

C_BG = '#F0F0F0'
C_CARD = '#FFFFFF'
C_BORDER = '#D0D0D0'
C_TEXT = '#1F1F1F'
C_SUB = '#666666'
C_BLUE = '#1E6FD9'
C_RED = '#C82828'
C_GREEN = '#1B7A1B'
F_UI = ('Segoe UI', 9)
F_TITLE = ('Segoe UI', 10, 'bold')
F_BIG = ('Consolas', 20)
F_MONO = ('Consolas', 9)


def safe_name(s):
    s = re.sub(r'[\\/:*?"<>|\r\n\t]', '_', str(s)).strip(' .')
    return s[:80] or 'unknown'


def unique_path(out_dir, base):
    path = os.path.join(out_dir, base + '.wav')
    n = 1
    while os.path.exists(path):
        path = os.path.join(out_dir, '%s(%d).wav' % (base, n))
        n += 1
    return path


def write_wav(path, raw, ch, rate):
    with open(path, 'wb') as f:
        f.write(b'RIFF' + struct.pack('<I', 36 + len(raw)) + b'WAVE')
        f.write(b'fmt ' + struct.pack('<IHHIIHH', 16, 1, ch, rate, rate * ch * 2, ch * 2, 16))
        f.write(b'data' + struct.pack('<I', len(raw)))
        f.write(raw)


def card(parent, title):
    outer = tk.Frame(parent, bg=C_BG)
    tk.Label(outer, text=title, bg=C_BG, fg=C_TEXT, font=F_TITLE, anchor='w').pack(fill='x', pady=(0, 4))
    body = tk.Frame(outer, bg=C_CARD, highlightbackground=C_BORDER, highlightthickness=1)
    body.pack(fill='x')
    return outer, body


class App:
    def __init__(self, root):
        self.root = root
        self.session = None
        self.script = None
        self.chunks = []
        self.lock = threading.Lock()
        self.recording = False
        self.fast_started = False
        self.t0 = None
        self.ch = 2
        self.rate = 44100
        self.msgq = queue.Queue()
        self.title = None
        self.artist = None
        self.track_no = 0
        self.saved = []
        self.out_dir = DEFAULT_OUT
        self.pid = None

        root.title('QQ音乐录音器 %s（Frida hook）' % APP_VER)
        root.geometry('820x520')
        root.configure(bg=C_BG)
        root.minsize(760, 480)

        self._toolbar()
        self._body()
        self._bottom()
        self.refresh_files()
        self.update_loop()

    # ---------- 顶部工具栏 ----------
    def _toolbar(self):
        bar = tk.Frame(self.root, bg=C_BG)
        bar.pack(fill='x', padx=10, pady=(8, 4))
        tk.Label(bar, text='输出目录', bg=C_BG, font=F_UI).pack(side='left')
        self.var_out = tk.StringVar(value=self.out_dir)
        tk.Entry(bar, textvariable=self.var_out, font=F_UI, width=38).pack(side='left', padx=6)
        tk.Button(bar, text='…', font=F_UI, width=3, command=self.pick_out).pack(side='left')
        tk.Button(bar, text='刷新列表', font=F_UI, command=self.refresh_files).pack(side='left', padx=(8, 0))
        tk.Button(bar, text='检测QQ音乐', font=F_UI, command=self.detect).pack(side='left', padx=4)
        # 加速解码（主动驱动解码器）
        self.var_boost = tk.BooleanVar(value=False)
        tk.Checkbutton(bar, text='⚡ 加速解码', variable=self.var_boost, bg=C_BG, font=F_UI,
                       command=lambda: self.logmsg('加速解码: ' + ('开（全速解整首，如需停止请手动）' if self.var_boost.get() else '关'))).pack(side='left', padx=(8, 0))

    # ---------- 主体 ----------
    def _body(self):
        body = tk.Frame(self.root, bg=C_BG)
        body.pack(fill='both', expand=True, padx=10, pady=4)
        left = tk.Frame(body, bg=C_CARD, highlightbackground=C_BORDER, highlightthickness=1)
        left.pack(side='left', fill='y', padx=(0, 8))
        self.tree = ttk.Treeview(left, show='tree', height=20)
        self.tree.column('#0', width=210, stretch=False)
        self.tree.pack(fill='both', expand=True, padx=2, pady=2)
        r1 = self.tree.insert('', 'end', text='录音控制', open=True)
        self.tree.insert(r1, 'end', text='开始 / 停止')
        self.tree.insert(r1, 'end', text='自动分文件（切歌）')
        self.file_root = self.tree.insert('', 'end', text='录制的文件', open=True)
        r3 = self.tree.insert('', 'end', text='转码', open=True)
        self.tree.insert(r3, 'end', text='转 BGM（24kHz 单声道）')
        r4 = self.tree.insert('', 'end', text='说明', open=True)
        self.tree.insert(r4, 'end', text='在线/离线均可录制')
        self.tree.insert(r4, 'end', text='歌名自动取自 OGG 标签')
        self.tree.bind('<<TreeviewSelect>>', self.on_select)

        right = tk.Frame(body, bg=C_BG)
        right.pack(side='left', fill='both', expand=True)

        o1, b1 = card(right, '当前状态')
        o1.pack(fill='x', pady=(0, 8))
        self.lbl_conn = tk.Label(b1, text='未连接——点「检测QQ音乐」或「开始录音」自动连接',
                                 bg=C_CARD, fg=C_SUB, font=F_UI, anchor='w', justify='left')
        self.lbl_conn.pack(fill='x', padx=10, pady=8)

        o2, b2 = card(right, '当前曲目')
        o2.pack(fill='x', pady=(0, 8))
        self.lbl_track = tk.Label(b2, text='（等待播放）', bg=C_CARD, fg=C_TEXT, font=('Segoe UI', 12, 'bold'),
                                  anchor='w', justify='left')
        self.lbl_track.pack(fill='x', padx=10, pady=(8, 2))
        self.lbl_timer = tk.Label(b2, text='00:00', bg=C_CARD, fg=C_TEXT, font=F_BIG, anchor='w')
        self.lbl_timer.pack(fill='x', padx=10)
        self.lbl_meta = tk.Label(b2, text='未开始录音', bg=C_CARD, fg=C_SUB, font=F_UI, anchor='w')
        self.lbl_meta.pack(fill='x', padx=10, pady=(0, 8))

        o3, b3 = card(right, '最近保存')
        o3.pack(fill='x', pady=(0, 8))
        self.lbl_file = tk.Label(b3, text='（尚未生成）', bg=C_CARD, fg=C_SUB, font=F_MONO, anchor='w', justify='left')
        self.lbl_file.pack(fill='x', padx=10, pady=8)

        o4, b4 = card(right, '日志')
        o4.pack(fill='both', expand=True)
        self.log = tk.Text(b4, height=6, font=F_MONO, bg=C_CARD, fg=C_TEXT, relief='flat', borderwidth=0)
        self.log.pack(fill='both', expand=True, padx=6, pady=6)
        self.log.configure(state='disabled')

    def _bottom(self):
        bar = tk.Frame(self.root, bg=C_BG)
        bar.pack(fill='x', padx=10, pady=(4, 10))
        self.btn_start = tk.Button(bar, text='● 开始录音', bg=C_BLUE, fg='white', font=('Segoe UI', 10, 'bold'),
                                   width=14, relief='flat', command=self.start)
        self.btn_start.pack(side='left')
        self.btn_stop = tk.Button(bar, text='■ 停止并保存', font=('Segoe UI', 10), width=14, state='disabled',
                                  relief='flat', command=self.stop)
        self.btn_stop.pack(side='left', padx=6)
        self.btn_conv = tk.Button(bar, text='转 BGM', font=('Segoe UI', 10), width=10, relief='flat',
                                  command=self.convert)
        self.btn_conv.pack(side='left', padx=(0, 6))
        tk.Button(bar, text='打开输出目录', font=('Segoe UI', 10), width=12, relief='flat',
                  command=self.open_dir).pack(side='left')

    # ---------- 事件 ----------
    def pick_out(self):
        d = filedialog.askdirectory(initialdir=self.out_dir)
        if d:
            self.out_dir = d.replace('\\', '/')
            self.var_out.set(self.out_dir)
            self.refresh_files()

    def on_select(self, ev):
        sel = self.tree.selection()
        if sel:
            txt = self.tree.item(sel[0], 'text')
            if txt.endswith('.wav'):
                self.lbl_file.configure(text=os.path.join(self.out_dir, txt))

    def detect(self):
        try:
            dev = frida.get_local_device()
            ts = [p for p in dev.enumerate_processes() if 'qqmusic' in p.name.lower()]
            if ts:
                self.pid = ts[0].pid
                self.lbl_conn.configure(text='✅ 已检测到 QQMusic.exe  pid=%d' % self.pid, fg=C_GREEN)
            else:
                self.lbl_conn.configure(text='❌ 未检测到 QQMusic.exe——请先打开 QQ音乐', fg=C_RED)
        except Exception as e:
            self.lbl_conn.configure(text='❌ frida 错误: ' + str(e)[:80], fg=C_RED)

    def refresh_files(self):
        for it in self.tree.get_children(self.file_root):
            self.tree.delete(it)
        try:
            files = sorted((f for f in os.listdir(self.out_dir) if f.endswith('.wav')), key=lambda x: -os.path.getmtime(os.path.join(self.out_dir, x)))
        except FileNotFoundError:
            files = []
        for f in files[:60]:
            self.tree.insert(self.file_root, 'end', text=f)

    def logmsg(self, s):
        self.log.configure(state='normal')
        self.log.insert('end', s + '\n')
        self.log.see('end')
        self.log.configure(state='disabled')

    def toggle_boost(self):
        pass   # 由 _start_fast_decode 代替

    # ---------- 保存 ----------
    def flush(self):
        with self.lock:
            raw = b''.join(self.chunks)
            self.chunks = []
        if not raw:
            return None
        if self.title:
            base = safe_name(self.title) + (('-' + safe_name(self.artist)) if self.artist else '')
        else:
            base = 'auto_%02d' % (self.track_no + 1)
        path = unique_path(self.out_dir, base)
        write_wav(path, raw, self.ch, self.rate)
        dur = len(raw) / (self.ch * 2 * self.rate)
        self.saved.append((path, dur))
        self.lbl_file.configure(text=path)
        self.logmsg('💾 保存: %s (%.1fs)' % (os.path.basename(path), dur))
        self.refresh_files()
        return path

    def update_loop(self):
        while True:
            try:
                kind, payload, data = self.msgq.get_nowait()
            except queue.Empty:
                break
            if kind == 'hook-ok':
                self.lbl_conn.configure(text='✅ hook 就绪（qmp_ogg.dll!qmp_ov_read_float）', fg=C_GREEN)
                self.logmsg('hook 就绪')
                if self.var_boost.get():
                    self.toggle_boost()
            elif kind == 'info':
                self.ch, self.rate = payload['channels'], payload['rate']
                self.logmsg('格式 %dch @ %dHz' % (self.ch, self.rate))
            elif kind == 'info-change':
                self.ch, self.rate = payload['channels'], payload['rate']
                self.logmsg('⚠ 格式变化 → %dch@%dHz' % (self.ch, self.rate))
            elif kind == 'tags':
                self.title, self.artist = payload.get('title'), payload.get('artist')
                name = self.title or '(未知歌名)'
                self.lbl_track.configure(text=name + (('  —  ' + self.artist) if self.artist else ''))
                self.logmsg('🎵 识别: %s%s' % (name, (' - ' + self.artist) if self.artist else ''))
            elif kind == 'track-change':
                self.track_no = payload.get('track', self.track_no + 1)
                if self.recording:
                    self.flush()
                self.title = self.artist = None
                self.lbl_track.configure(text='（切歌中…）')
                self.logmsg('🔀 切歌 → 第 %d 首' % (self.track_no + 1))
            elif kind == 'pcm' and data:
                with self.lock:
                    self.chunks.append(bytes(data))
                if self.var_boost.get() and self.recording and not self.fast_started:
                    self._start_fast_decode()
            elif kind == 'fast-decode-begin':
                self.lbl_meta.configure(text='⚡ 全速解码中（总时长 %.1fs）…' % (payload.get('total') or 0))
                self.logmsg('⚡ 全速解码开始（总时长 %.1fs）' % (payload.get('total') or 0))
            elif kind == 'fast-decode':
                if payload.get('ok'):
                    frames = payload.get('frames', 0)
                    self.logmsg('⚡ 解码完成: %d 帧 / %.1fs 音频 / 耗时 %dms' % (frames, frames / max(1, self.rate), payload.get('ms', 0)))
                else:
                    self.logmsg('⚡ 加速解码失败: %s' % payload.get('err'))
                if self.recording:
                    self.stop()
            elif kind == 'clock-boost':
                self.logmsg('⏩ 加速: %s x%s' % (payload.get('on'), payload.get('factor')))
            elif kind == 'call':
                pass
            elif kind == 'pcm-err':
                self.logmsg('[ERR] ' + str(payload.get('msg'))[:120])
        if self.recording and self.t0:
            el = int(time.time() - self.t0)
            with self.lock:
                mb = sum(len(c) for c in self.chunks) / 1048576
            self.lbl_timer.configure(text='%02d:%02d' % (el // 60, el % 60))
            self.lbl_meta.configure(text='%dch @ %dHz  |  %.1f MB' % (self.ch, self.rate, mb))
        self.root.after(200, self.update_loop)

    def on_message(self, msg, data):
        if msg['type'] == 'send':
            p = msg['payload']
            if isinstance(p, dict):
                self.msgq.put((p.get('type'), p, data))
            else:
                self.msgq.put(('js', str(p), None))
        else:
            self.msgq.put(('err', msg.get('description', str(msg)), None))

    def ensure_attached(self):
        if self.session:
            return True
        dev = frida.get_local_device()
        ts = [p for p in dev.enumerate_processes() if 'qqmusic' in p.name.lower()]
        if not ts:
            messagebox.showerror('未找到 QQ音乐', '请先打开 QQ音乐客户端（保持运行）')
            return False
        self.pid = ts[0].pid
        self.session = frida.attach(self.pid)
        self.script = self.session.create_script(JS)
        self.script.on('message', self.on_message)
        self.script.load()
        self.lbl_conn.configure(text='✅ 已连接 QQMusic pid=%d' % self.pid, fg=C_GREEN)
        time.sleep(0.3)
        return True

    def start(self):
        try:
            if not self.ensure_attached():
                return
            with self.lock:
                self.chunks = []
            self.saved = []
            self.recording = True
            self.fast_started = False
            self.t0 = time.time()
            self.btn_start.configure(state='disabled')
            self.btn_stop.configure(state='normal')
            if self.var_boost.get():
                self.lbl_meta.configure(text='⚡ 加速模式——等待播放以获取解码器…')
            else:
                self.lbl_meta.configure(text='录音中——在 QQ音乐播放歌曲…')
            self.logmsg('--- 开始录音%s ---' % ('（加速解码）' if self.var_boost.get() else ''))
        except Exception as e:
            messagebox.showerror('启动失败', str(e))
            self.btn_start.configure(state='normal')

    def _start_fast_decode(self):
        """后台线程调用 fastDecode（全速解整首，阻塞直到完成）"""
        self.fast_started = True
        self.logmsg('⚡ 已获取解码器——开始全速解码…')

        def worker():
            try:
                self.script.exports_sync.fast_decode()
            except Exception as e:
                self.msgq.put(('err', 'fastDecode: ' + str(e), None))
        threading.Thread(target=worker, daemon=True).start()

    def stop(self):
        self.recording = False
        self.flush()
        n = len(self.saved)
        self.lbl_meta.configure(text='✅ 已保存 %d 个文件' % n if n else '未录到数据')
        self.btn_start.configure(state='normal')
        self.btn_stop.configure(state='disabled')

    def convert(self):
        try:
            node = os.path.join(ROOT, 'node.exe')
            if not os.path.exists(node):
                node = 'node'
            script = os.path.join(ROOT, 'tools', 'music', 'convert-wav.js')
            out = subprocess.run([node, script], cwd=ROOT, capture_output=True, text=True, timeout=300)
            self.logmsg((out.stdout or '').strip()[:1200] or '(无输出)')
            if out.returncode != 0:
                self.logmsg('转码错误: ' + (out.stderr or '')[:300])
            messagebox.showinfo('转 BGM 完成', '见日志输出')
        except Exception as e:
            messagebox.showerror('转码失败', str(e))

    def open_dir(self):
        try:
            os.makedirs(self.out_dir, exist_ok=True)
            os.startfile(self.out_dir.replace('/', '\\'))
        except Exception as e:
            messagebox.showerror('打开失败', str(e))


if __name__ == '__main__':
    root = tk.Tk()
    App(root)
    root.mainloop()
