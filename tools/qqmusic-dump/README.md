# qqmusic-dump —— QQ音乐录音工具（Frida hook，无损 PCM）

## 背景

QQ音乐新版加密（QMCv2）无法用 `tools/qmc-decode.js` 解密（后者只支持 QMCv1——酷狗/酷我/咪咕）。
本工具用 **Frida hook** 在 QQ音乐进程内抓取解码后的 PCM——**无损、不经系统混音**。

## 方案（主：Frida hook / 备：WASAPI 录音）

| 方案 | 文件 | 原理 | 音质 | 依赖 |
|---|---|---|---|---|
| **主：Frida hook** | `_hook.py` / `recorder-gui.py` + `_hook_js.txt` | hook `qmp_ogg.dll!qmp_ov_read_float`（libvorbis 解码输出） | **无损 PCM** | Python + frida |
| 备：WASAPI loopback | `recorder.ps1` | 录系统播放输出 | 重编码 | 零依赖（PS + .NET） |

**环境**（Frida 方案）：
- Python：`D:\Python\python.exe`（3.13）
- frida：`D:\Python\python.exe -m pip install frida frida-tools`（已装 17.24.3）

## 用法

### GUI（推荐）

```powershell
D:\Python\python.exe tools\qqmusic-dump\recorder-gui.py
```

1. 打开 QQ音乐（保持运行）
2. 点「● 开始录音」→ 播放歌曲
3. 点「■ 停止并保存」→ 生成 `D:/Music/qqmusic-dump/wav/auto_NN.wav`
4. 点「转 BGM」→ 调用 `tools/music/convert-wav.js` 生成 `public/music/bgm-NN.wav`

### CLI

```powershell
D:\Python\python.exe tools\qqmusic-dump\_hook.py                # 回车停止
D:\Python\python.exe tools\qqmusic-dump\_hook.py --seconds 120  # 录 120 秒
```

### 备用（无 Frida 环境时）

```powershell
powershell -ExecutionPolicy Bypass -File tools\qqmusic-dump\recorder.ps1        # GUI
powershell -ExecutionPolicy Bypass -File tools\qqmusic-dump\recorder.ps1 -Cli 120  # CLI
```

## 输出

- 文件名：`auto_NN.wav`（自动递增，与 `tools/music/convert-wav.js` 的 `auto_*` 扫描兼容）
- 格式：PCM 16bit / 双声道 / 源采样率（44.1k 或 48k，由 `qmp_ov_info` 读取）
- 转 BGM：`node tools/music/convert-wav.js` → 24kHz 单声道（浏览器原生播放）

## 技术细节（Frida hook）

```
hook 点：qmp_ogg.dll!qmp_ov_read_float
  签名：long qmp_ov_read_float(vorbis_dsp_state *vf, float ***pcm_channels, int samples, int *bitstream)
  时机：onLeave（解码完成）—— pcm_channels 为输出（float** 每声道指针数组）
  格式：qmp_ov_info(vf, -1) 返回 vorbis_info* {version, channels, rate, ...}
  转换：float32 → int16（×0.85 防削波——QQ音乐输出常近满幅）
```

**已验证**：
- QQMusic 32 位进程（ia32），Frida 17 x64 可跨架构 attach
- 播放 OGG（.mgg）时 `qmp_ov_read_float` 稳定触发（5 分钟 ~22k 次调用）
- 10 秒录音 = 1.8MB WAV（44100×2ch×2bytes×10.5s 精确匹配），非零率 100%
- FLAC（.mflac）走 `qmp_flac.dll!DecodeFlac`（当前未接——如需支持可扩展）

## 已知限制

- **仅 OGG 格式（.mgg）**——FLAC（.mflac）需另 hook `qmp_flac.dll`
- 录制中切换歌曲不会自动分段（一次录一首，或手动停止后再录）
- QQ音乐版本升级可能改变 `qmp_ogg.dll` 的导出（届时需重新探测）
- 录音文件不入库（`.gitignore`: `tools/qqmusic-dump/*.wav|*.pcm`）

## GUI（三种启动方式，任选）

### 方式 A：bat 启动器（**推荐——最稳**）

```
双击  qqmusic-dump\启动录音器.bat
```
- 用 `D:\Python\pythonw.exe` 直接跑 `qqmusic-recorder.py`（无黑窗）
- **优势**：frida 在 python 直跑下 100% 正常（已验证）；无需打包
- 前提：Python 在 `D:\Python`（否则改 bat 里的 PY 路径）

### 方式 B：onedir exe

```
tools/qqmusic-dump/dist/qqmusic-recorder/qqmusic-recorder.exe
（必须保持整个目录完整——依赖在 _internal\）
```
- 已做 frida TEMP 重定向（`D:\Temp`），修复了 `error creating directory ... Permission denied`

### 方式 C：python 直跑

```powershell
D:\Python\python.exe tools\qqmusic-dump\qqmusic-recorder.py
```

**打包踩坑记录**（2026-12-04）：
- onefile 模式：`Could not create temporary directory!`（%TEMP% 被环境拦截 / C 盘仅剩 3.6GB）
- onedir 模式 + frida：`frida-xxx: Permission denied`——PyInstaller 环境下 frida 临时目录解析异常
  → 修复：GUI 源码在 `import frida` 前将 `TEMP/TMP/tempfile.tempdir` 重定向到 `D:\Temp`
- 最稳：bat 启动器（python 直跑）

- 界面样式参考 SuzerainGUI：顶部工具栏（输出目录/刷新/检测/时钟加速）→ 左侧树导航 + 右侧卡片（状态/当前曲目/最近保存/日志）→ 底部按钮栏
- 首次运行需 QQ音乐已启动；「检测QQ音乐」确认 pid
- 重新打包（onedir）：
  ```powershell
  cd tools/qqmusic-dump
  D:\Python\Scripts\pyinstaller.exe --onedir --windowed --name qqmusic-recorder ^
    --add-data "C:\Users\dell\Desktop\狼人杀在线版 1.0.0\tools\qqmusic-dump\_hook_js.txt;." ^
    --distpath dist --workpath build --specpath build --noconfirm qqmusic-recorder.py
  ```
- 打包产物（dist/ build/ *.spec）不入库（.gitignore）

## 在线 / 离线播放

**两种都支持，无需区分**（2026-10-28 实测）：

| 场景 | 解码路径 | 实测 |
|---|---|---|
| 离线（本地 .mgg） | qmp_ogg.dll!qmp_ov_read_float | ✅ 10s 录音 1.8MB，非零 100% |
| **在线（流媒体）** | **同一路径**（QQ音乐缓存为 OGG 后解码） | ✅ **15s 录音 2.6MB，非零 100%** |

- 6 分钟多格式探测：ogg 31,744 次调用 / flac 0 / MP3-AAC 未加载 —— 在线流统一走 OGG 解码

## v1.1 新增功能（2026-12-04）

### ① 自动识别歌名
- 来源：OGG 标签（`qmp_ov_comment` → TITLE/ARTIST/ALBUM）——不依赖窗口标题（QQ音乐窗口标题只有“QQ音乐”）
- 文件名：`歌名-歌手.wav`（非法字符自动替换；重名自动加 `(1)` 序号）
- 无标签时回退为 `auto_NN.wav`

### ② 切歌自动分文件
- 检测：`qmp_ov_read_float` 的 `vf`（解码器实例）变化 + 距上次调用 >1.5s（防暂停/恢复误判）
- 行为：切歌瞬间自动保存当前文件 → 开新文件
- GUI/CLI 均支持（GUI 日志显示“🔀 切歌 → 第 N 首”）

### ③ 加速解码（v1.2，主动驱动——真正快）

**原理**：不等播放——拿到解码器句柄（`vorbis_dsp_state *vf`）后，主动 `qmp_ov_time_seek(vf, 0)` + 循环 `qmp_ov_read_float` 全速解完整首。几秒完成（不受播放速度限制）。

- 用法：GUI 勾选「⚡ 加速解码」→ 开始录音 →（需先播放一下拿到句柄）→ 自动全速解码 → 完成自动停止
- CLI：`python _hook.py --fast`
- 注意：会与播放器争用同一解码器（可能爆音/跳变）——加速模式预期行为
- 旧的时钟 hack（`--boost N`）保留作为备用（hook GetTickCount/timeGetTime），但实测对本版本 QQ 音乐无效

### ④ 其他
- GUI 新增“当前曲目”卡片（实时显示歌名-歌手）
- GUI 文件列表按修改时间倒序、点击可查看路径
- 切歌时若采样率变化会提示（WAV 头按首帧格式写——建议单曲录制：停→换歌→再开始）
- FLAC 无损在线流（SQ/Hi-Res）若走 qmp_flac.dll 则当前不支持（需扩展 DecodeFlac hook）