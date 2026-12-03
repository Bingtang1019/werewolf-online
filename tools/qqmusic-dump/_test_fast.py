import frida, sys, io, time
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

for _k in ('TEMP', 'TMP'):
    import os
    os.environ[_k] = r'D:\Temp'
import tempfile
tempfile.tempdir = r'D:\Temp'

js = open(r'C:\Users\dell\Desktop\狼人杀在线版 1.0.0\tools\qqmusic-dump\_hook_js.txt', 'r', encoding='utf-8').read()
dev = frida.get_local_device()
targets = [p for p in dev.enumerate_processes() if 'qqmusic' in p.name.lower()]
if not targets:
    print('QQMusic 未运行'); sys.exit(1)
session = frida.attach(targets[0].pid)
msgs = []
def on_message(msg, data):
    if msg['type'] == 'send':
        msgs.append(msg['payload'])
    else:
        msgs.append('ERR: ' + str(msg.get('description', msg)))
script = session.create_script(js)
script.on('message', on_message)
try:
    script.load()
    print('LOAD OK')
except Exception as e:
    print('LOAD FAIL:', e); session.detach(); sys.exit(1)
time.sleep(0.6)
print('msgs:', msgs[:3])

# 检查 rpc 方法
try:
    r = script.exports_sync.fast_decode()   # 没有 vf 时应返回 False + 发 no-vf
    print('fast_decode ->', r)
except Exception as e:
    print('fast_decode err:', e)
time.sleep(0.5)
print('msgs(2):', msgs[-3:])
session.detach()
