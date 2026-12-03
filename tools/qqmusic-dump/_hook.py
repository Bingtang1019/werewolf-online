#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
_hook.py —— QQ音乐 PCM 抓取（Frida hook qmp_ov_read_float）—— CLI 版
================================================================
功能：
  · 无损抓 PCM（在线/离线都支持）
  · 自动识别歌名（OGG 标签 TITLE/ARTIST → 文件名）
  · 切歌自动分文件（vf 变化检测）
  · 虚拟时钟加速（--boost N，实验性：hook GetTickCount 让播放器时间快进）

用法：
  python _hook.py                    # 回车停止
  python _hook.py --seconds 120      # 录 120 秒
  python _hook.py --boost 8          # 开启 8x 虚拟时钟加速（实验）
  python _hook.py --out D:/Music/qqmusic-dump/wav
"""
import argparse
import io
import os
import re
import struct
import sys
import threading
import time

try:
    import frida
except ImportError:
    print('缺少 frida：D:\\Python\\python.exe -m pip install frida frida-tools')
    sys.exit(1)

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

JS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), '_hook_js.txt')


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


class Recorder:
    def __init__(self, out_dir, boost=0):
        self.out_dir = out_dir
        self.boost = boost
        self.chunks = []
        self.lock = threading.Lock()
        self.ch = 2
        self.rate = 44100
        self.title = None
        self.artist = None
        self.track_no = 0
        self.saved = []          # [(path, seconds)]
        self.session = None
        self.script = None
        self.running = True

    # ---------- 保存当前累积 ----------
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
        print('\n💾 保存: %s  (%.1fs / %.1fMB)' % (path, dur, len(raw) / 1048576), flush=True)
        return path

    def on_message(self, msg, data):
        if msg['type'] != 'send':
            return
        p = msg['payload']
        if not isinstance(p, dict):
            return
        t = p.get('type')
        if t == 'hook-ok':
            print('✅ hook 就绪', flush=True)
        elif t == 'info':
            self.ch, self.rate = p['channels'], p['rate']
            print('格式: %dch @ %dHz' % (self.ch, self.rate), flush=True)
        elif t == 'info-change':
            self.ch, self.rate = p['channels'], p['rate']
            print('⚠ 格式变化: %s → %dch@%dHz' % (p.get('old'), self.ch, self.rate), flush=True)
        elif t == 'tags':
            self.title, self.artist = p.get('title'), p.get('artist')
            name = self.title or '(未知歌名)'
            print('\n🎵 识别到: %s%s' % (name, (' - ' + self.artist) if self.artist else ''), flush=True)
        elif t == 'track-change':
            self.track_no = p.get('track', self.track_no + 1)
            # 切歌 → 先保存当前曲目
            self.flush()
            self.title = self.artist = None
            print('🔀 切歌（第 %d 首）' % (self.track_no + 1), flush=True)
        elif t == 'pcm' and data:
            with self.lock:
                self.chunks.append(bytes(data))
        elif t == 'clock-boost':
            print('⏩ 虚拟时钟加速: %s (x%s)  hooked=%s' % (p.get('on'), p.get('factor'), p.get('hooked', '')), flush=True)
        elif t == 'tag-err':
            print('[标签读取失败] ' + str(p.get('msg'))[:120], flush=True)

    def run(self, seconds=0):
        dev = frida.get_local_device()
        targets = [p for p in dev.enumerate_processes() if 'qqmusic' in p.name.lower()]
        if not targets:
            print('❌ QQMusic 未运行——请先打开 QQ music 客户端')
            return 1
        pid = targets[0].pid
        print('QQMusic pid=%d，attach…' % pid, flush=True)
        self.session = frida.attach(pid)
        js = open(JS_PATH, 'r', encoding='utf-8').read()
        self.script = self.session.create_script(js)
        self.script.on('message', self.on_message)
        self.script.load()
        time.sleep(0.5)

        if self.boost > 0:
            try:
                self.script.exports_sync.enable_clock_boost(self.boost)
            except Exception as e:
                print('加速开启失败: %s' % e, flush=True)

        t0 = time.time()
        print('\n🎙 录音中…  按 Enter 停止' if seconds == 0 else '\n🎙 录音中（%d 秒）…' % seconds, flush=True)
        if seconds > 0:
            while time.time() - t0 < seconds:
                time.sleep(0.5)
                with self.lock:
                    kb = sum(len(c) for c in self.chunks) // 1024
                print('\r  %ds  %dKB  [%s]' % (int(time.time() - t0), kb, self.title or '等待识别'), end='', flush=True)
        else:
            try:
                input()
            except EOFError:
                time.sleep(3)

        self.flush()   # 保存最后一段
        if self.boost > 0:
            try:
                self.script.exports_sync.disable_clock_boost()
            except Exception:
                pass
        self.session.detach()
        if not self.saved:
            print('\n⚠ 没有录到数据——确认 QQ音乐正在播放（OGG 音质）、音量非静音')
            return 1
        print('\n共保存 %d 个文件:' % len(self.saved))
        for p, d in self.saved:
            print('  %s  (%.1fs)' % (p, d))
        print('\n转 BGM: node tools/music/convert-wav.js')
        return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--seconds', type=int, default=0)
    ap.add_argument('--out', default='D:/Music/qqmusic-dump/wav')
    ap.add_argument('--boost', type=int, default=0, help='虚拟时钟加速倍数（0=关，实验性）')
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    return Recorder(args.out, args.boost).run(args.seconds)


if __name__ == '__main__':
    sys.exit(main())
