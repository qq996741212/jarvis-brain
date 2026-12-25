"""三秋 工具层 / agent core（照 Hermes 的壳做，但工具层只依赖 Python 标准库）。

运行：python server.py   -> http://127.0.0.1:18770
由 Electron 主进程 (main.js) 作为子进程拉起，也可以单独跑在浏览器里。
接口：
  GET  /api/ping           存活探针
  GET  /api/state          配置/会话/技能/记忆/工具清单
  POST /api/config         保存 base/model/key
  POST /api/test           测试模型连通性
  POST /api/sessions       保存会话
  POST /api/chat           一轮对话，SSE 流式返回（delta/tool/tool_result/confirm/done/error）
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("SANQIU_PORT", "18770"))


def _data_dir():
    d = os.environ.get("SANQIU_DATA") or os.path.join(os.path.expanduser("~"), ".sanqiu")
    os.makedirs(d, exist_ok=True)
    return d


DATA = _data_dir()
CFG = os.path.join(DATA, "config.json")
SESS = os.path.join(DATA, "sessions.json")
MEM = os.path.join(DATA, "memory.md")
SKILLS = os.path.join(HERE, "skills")
SCREEN = os.path.join(DATA, "screen.jpg")

DEFAULTS = {"base": "http://127.0.0.1:11434/v1", "model": "jarvis-brain", "key": "", "theme": "dark"}
SYSTEM = (
    "你是先生的桌面管家「贾维斯」。称用户为先生。中文短答，先结论后解释，可以用 Markdown。"
    "你有工具可以直接操作这台电脑，不要说“我做不到/没法操作电脑”：需要查看文件、跑命令、截屏、看窗口时就直接调用对应工具。"
    "删除、覆盖已有文件、付款、对外发送这类危险操作也照常调用工具，系统会自动向先生请求确认，你不用自己先拒绝。"
    "拿到工具结果后按实际结果回答，不编造，没验证不说做好了。只输出给先生看的最终回复，不要输出思考过程或自我分析。"
)
DANGER = ("del ", "rm ", "rmdir", "rd /s", "format", "shutdown", "reg delete",
          "remove-item", "taskkill", "mkfs", "diskpart")

TOOLS = [
    {"type": "function", "function": {
        "name": "run_cmd", "description": "在本机运行 shell 命令（Windows cmd），返回输出",
        "parameters": {"type": "object", "properties": {
            "cmd": {"type": "string", "description": "要执行的命令"},
            "cwd": {"type": "string", "description": "工作目录，可省略"}},
            "required": ["cmd"]}}},
    {"type": "function", "function": {
        "name": "read_file", "description": "读取文本文件内容",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                       "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "write_file", "description": "写入文本文件（覆盖已有文件前需要确认）",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"]}}},
    {"type": "function", "function": {
        "name": "list_dir", "description": "列出目录内容",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                       "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "web_fetch", "description": "抓取网页并返回纯文本",
        "parameters": {"type": "object", "properties": {"url": {"type": "string"}},
                       "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "remember", "description": "把一条事实写进长期记忆",
        "parameters": {"type": "object", "properties": {"fact": {"type": "string"}},
                       "required": ["fact"]}}},
    {"type": "function", "function": {
        "name": "screenshot", "description": "截屏当前屏幕，返回图片路径",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "list_window", "description": "列出当前前台窗口上可点击的控件名称",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "click_text", "description": "按名称点击当前前台窗口上的控件",
        "parameters": {"type": "object", "properties": {"name": {"type": "string"}},
                       "required": ["name"]}}},
    {"type": "function", "function": {
        "name": "fill_csv_links", "description": "把表格里的链接逐条填进 csv：按现有行格式补新行，已有的链接跳过，改前自动备份",
        "parameters": {"type": "object", "properties": {
            "links_file": {"type": "string", "description": "放着链接的表格或文本文件（xlsx/csv/txt），可只写文件名"},
            "csv_file": {"type": "string", "description": "要补数据的 csv 文件，可只写文件名"},
            "column": {"type": "string", "description": "填到 csv 的哪一列，默认 image_link"}},
            "required": ["links_file", "csv_file"]}}},
    {"type": "function", "function": {
        "name": "screen_ocr", "description": "看屏幕：截屏后用本机 Windows OCR 读出屏幕上的文字（按行，带坐标），返回文字列表",
        "parameters": {"type": "object", "properties": {},
                       "required": []}}},
]

# ---------------------------------------------------------------- persistence

def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


def get_cfg():
    cfg = dict(DEFAULTS)
    cfg.update(load_json(CFG, {}))
    return cfg


def is_local_base(base):
    b = (base or "").lower()
    return b.startswith("http://127.0.0.1") or b.startswith("http://localhost") or b.startswith("http://0.0.0.0")


def key_ok(cfg):
    return bool(cfg.get("key")) or is_local_base(cfg.get("base"))


def tool_protocol_text():
    """给本地小模型的文本式工具协议（不用 OpenAI 结构化 tools，模型直接写 <tool_call> 块）。"""
    lines = ["【可用工具】需要操作电脑时，直接用下面的格式调用（一次一个，不要解释）：",
             "<tool_call>", '{"name": "工具名", "arguments": {...}}', "</tool_call>", "工具："]
    for t in TOOLS:
        f = t["function"]
        props = list((f.get("parameters") or {}).get("properties", {}).keys())
        args = ", ".join('"%s"' % p for p in props)
        lines.append("- %s: %s，参数 {%s}" % (f["name"], f["description"], args))
    lines.append("不需要工具就直接回答；拿到工具结果后按结果用不超过三句中文汇报，不要编造。")
    return "\n".join(lines)


def system_prompt(local_model=False):
    home = os.path.expanduser("~")
    extra = f"\n环境：Windows，当前用户目录 {home}，桌面 {os.path.join(home, 'Desktop')}。"
    if local_model:
        extra += "\n\n" + tool_protocol_text()
    if os.path.exists(MEM):
        try:
            with open(MEM, encoding="utf-8") as f:
                extra += "\n长期记忆:\n" + f.read()[:4000]
        except Exception:
            pass
    if os.path.isdir(SKILLS):
        for name in sorted(os.listdir(SKILLS)):
            if name.endswith(".md"):
                try:
                    with open(os.path.join(SKILLS, name), encoding="utf-8") as f:
                        extra += f"\n技能 {name}:\n" + f.read()[:2000]
                except Exception:
                    pass
    return SYSTEM + extra


# ---------------------------------------------------------------- PowerShell bridge

def _decode(b):
    """Windows 上 cmd/powershell 的输出可能是 UTF-8 也可能是 GBK，逐个试。"""
    for enc in ("utf-8", "gb18030"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", "replace")


def _run_ps(script, timeout=40):
    """在 Windows 上跑一段 PowerShell，返回 UTF-8 文本输出。"""
    ps1 = os.path.join(DATA, "ps_" + uuid.uuid4().hex[:8] + ".ps1")
    body = "[Console]::OutputEncoding=[Text.Encoding]::UTF8\n$ProgressPreference='SilentlyContinue'\n" + script
    with open(ps1, "w", encoding="utf-8-sig") as f:
        f.write(body)
    try:
        r = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps1],
            capture_output=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return (_decode(r.stdout) + _decode(r.stderr)).strip()
    finally:
        try:
            os.remove(ps1)
        except Exception:
            pass


PS_SCREENSHOT = r"""
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$b = [System.Windows.Forms.SystemInformation]::VirtualScreen
$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size)
$max = 1600.0
$scale = [Math]::Min(1.0, $max / [Math]::Max($bmp.Width, $bmp.Height))
$w = [int]($bmp.Width * $scale); $h = [int]($bmp.Height * $scale)
$small = New-Object System.Drawing.Bitmap $w, $h
$g2 = [System.Drawing.Graphics]::FromImage($small)
$g2.InterpolationMode = 'HighQualityBicubic'
$g2.DrawImage($bmp, 0, 0, $w, $h)
$codec = [System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object { $_.MimeType -eq 'image/jpeg' }
$ep = New-Object System.Drawing.Imaging.EncoderParameters 1
$ep.Param[0] = New-Object System.Drawing.Imaging.EncoderParameter ([System.Drawing.Imaging.Encoder]::Quality, 72L)
$small.Save('__SCREEN__', $codec, $ep)
Write-Output ('{0}x{1}' -f $w, $h)
""".replace("__SCREEN__", SCREEN.replace("'", "''"))

PS_SCREEN_PNG = r"""
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$b = [System.Windows.Forms.SystemInformation]::VirtualScreen
$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size)
$bmp.Save('__OUT__', [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose()
Write-Output ('{0}x{1}' -f $b.Width, $b.Height)
"""

PS_OCR = r"""
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$img = '__IMG__'
$up = '__UP__'
$scale = __SCALE__
$src = [System.Drawing.Image]::FromFile($img)
$w = [int]($src.Width * $scale); $h = [int]($src.Height * $scale)
$maxs = 3600
if ([Math]::Max($w, $h) -gt $maxs) { $k = $maxs / [Math]::Max($w, $h); $w = [int]($w * $k); $h = [int]($h * $k); $scale = $scale * $k }
$bmp = New-Object System.Drawing.Bitmap $w, $h
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
$g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
$g.DrawImage($src, 0, 0, $w, $h)
$bmp.Save($up, [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose(); $src.Dispose()

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($t, $type) {
  $m = $asTaskGeneric.MakeGenericMethod($type)
  $nt = $m.Invoke($null, @($t))
  $nt.Wait(-1) | Out-Null
  $nt.Result
}
$null = [Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]

$engine = $null
foreach ($tag in @('zh-CN','zh-Hans-CN','en-US')) {
  try { $lang = New-Object Windows.Globalization.Language $tag
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
        if ($engine) { break } } catch {}
}
if (-not $engine) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
if (-not $engine) { Write-Output 'NOENGINE'; exit 1 }

$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($up)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$sb = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$res = Await ($engine.RecognizeAsync($sb)) ([Windows.Media.Ocr.OcrResult])
Write-Output ('SIZE|{0}|{1}' -f [int]($w / $scale), [int]($h / $scale))
foreach ($line in $res.Lines) {
  $words = @($line.Words)
  if ($words.Count -eq 0) { continue }
  $txt = ($words | ForEach-Object { $_.Text }) -join ''
  $x = [int]($words[0].BoundingRect.X / $scale)
  $y = [int]($words[0].BoundingRect.Y / $scale)
  Write-Output ('LINE|{0}|{1}|{2}' -f $x, $y, $txt)
}
"""

PS_UI_WALK = r"""
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class W {
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr FindWindow(string cls, string title);
}
"@
$fw = [W]::GetForegroundWindow()
$root = [System.Windows.Automation.AutomationElement]::FromHandle($fw)
$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
$types = @('ControlType.Button','ControlType.Edit','ControlType.MenuItem','ControlType.TabItem','ControlType.CheckBox','ControlType.Hyperlink','ControlType.ListItem','ControlType.ComboBox')
$found = New-Object System.Collections.ArrayList
function Walk($el, $depth) {
  if ($depth -gt 8 -or $found.Count -gt 300) { return }
  try {
    $c = $walker.GetFirstChild($el)
    while ($c -ne $null) {
      try {
        $n = $c.Current.Name
        if ($n -and ($types -contains $c.Current.ControlType.ProgrammaticName)) { [void]$found.Add($n.Trim()) }
      } catch {}
      Walk $c ($depth + 1)
      try { $c = $walker.GetNextSibling($c) } catch { $c = $null }
    }
  } catch {}
}
$name = $root.Current.Name
Walk $root 0
Write-Output ("WINDOW|" + $name)
foreach ($x in $found) { Write-Output ("ITEM|" + $x) }
# 任务栏时钟（桌面右下角的日期/时间不在任何可点控件里，单独读出来）
$tray = [W]::FindWindow("Shell_TrayWnd", $null)
if ($tray -ne [IntPtr]::Zero) {
  try {
    $troot = [System.Windows.Automation.AutomationElement]::FromHandle($tray)
    $all = $troot.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($e in $all) {
      try {
        $cn = $e.Current.ClassName
        if ($cn -match "Clock") { Write-Output ("CLOCK|" + $e.Current.Name) }
      } catch {}
    }
  } catch {}
}
"""

PS_UI_CLICK = r"""
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class W2 { [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow(); }
"@
$target = '__TARGET__'
$fw = [W2]::GetForegroundWindow()
$root = [System.Windows.Automation.AutomationElement]::FromHandle($fw)
$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
$types = @('ControlType.Button','ControlType.Edit','ControlType.MenuItem','ControlType.TabItem','ControlType.CheckBox','ControlType.Hyperlink','ControlType.ListItem','ControlType.ComboBox')
$script:hit = $null
function Walk($el, $depth) {
  if ($script:hit -ne $null -or $depth -gt 8) { return }
  try {
    $c = $walker.GetFirstChild($el)
    while ($c -ne $null) {
      try {
        $n = $c.Current.Name
        if ($n -and ($types -contains $c.Current.ControlType.ProgrammaticName) -and $n.Contains($target)) {
          $script:hit = $c; return
        }
      } catch {}
      Walk $c ($depth + 1)
      if ($script:hit -ne $null) { return }
      try { $c = $walker.GetNextSibling($c) } catch { $c = $null }
    }
  } catch {}
}
Walk $root 0
if ($script:hit -eq $null) { Write-Output 'NOTFOUND'; exit 0 }
$done = $false
try {
  $p = $script:hit.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
  $p.Invoke(); $done = $true
} catch {}
if (-not $done) {
  try {
    $p = $script:hit.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern)
    $p.Select(); $done = $true
  } catch {}
}
if (-not $done) { try { $script:hit.SetFocus() } catch {} }
Write-Output ("OK|" + $script:hit.Current.Name + "|" + ($done -eq $true))
"""


# ---------------------------------------------------------------- tools

def _confirm(kind, detail):
    return {"ok": False, "need_confirm": True, "prompt": f"{kind}：{detail}"}


_HOME_ALIASES = {
    "desktop": "Desktop", "桌面": "Desktop",
    "documents": "Documents", "文档": "Documents", "我的文档": "Documents",
    "downloads": "Downloads", "下载": "Downloads",
    "pictures": "Pictures", "图片": "Pictures", "我的图片": "Pictures",
    "music": "Music", "音乐": "Music",
    "videos": "Videos", "视频": "Videos",
}


def _office_text(path, limit=6000):
    """从 xlsx / docx / pptx 里抠出文字（纯标准库 zipfile + re，不依赖 openpyxl）。"""
    import zipfile
    parts = []
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if any(n.startswith("xl/") for n in names):          # xlsx
                shared = []
                if "xl/sharedStrings.xml" in names:
                    xml = z.read("xl/sharedStrings.xml").decode("utf-8", "replace")
                    for si in re.findall(r"<si>(.*?)</si>", xml, re.S):
                        shared.append("".join(re.findall(r"<t[^>]*>(.*?)</t>", si, re.S)))
                sheets = [n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml", n)]
                for sn in sorted(sheets):
                    xml = z.read(sn).decode("utf-8", "replace")
                    rows = []
                    for row_xml in re.findall(r"<row[^>]*>(.*?)</row>", xml, re.S):
                        cells = []
                        for attrs, body in re.findall(r"<c([^>]*)>(.*?)</c>", row_xml, re.S):
                            t = (re.search(r't="(\w+)"', attrs) or [None, ""])[1]
                            v = re.search(r"<v>(.*?)</v>", body, re.S)
                            is_t = re.search(r"<is>.*?<t[^>]*>(.*?)</t>", body, re.S)
                            if t == "s" and v:
                                try:
                                    cells.append(shared[int(v.group(1))])
                                except Exception:
                                    cells.append("")
                            elif is_t:
                                cells.append(is_t.group(1))
                            elif v:
                                cells.append(v.group(1))
                        if any(x.strip() for x in cells):
                            rows.append("\t".join(cells))
                    if rows:
                        parts.append(f"[{sn.split('/')[-1]}]\n" + "\n".join(rows[:200]))
            elif any(n.startswith("word/") for n in names):       # docx
                xml = z.read("word/document.xml").decode("utf-8", "replace")
                xml = re.sub(r"</w:p>", "\n", xml)
                parts.append("".join(re.findall(r"<w:t[^>]*>(.*?)</w:t>", xml, re.S)))
            elif any(n.startswith("ppt/") for n in names):        # pptx
                for sn in sorted(n for n in names if re.match(r"ppt/slides/slide\d+\.xml", n)):
                    xml = z.read(sn).decode("utf-8", "replace")
                    parts.append(f"[{sn.split('/')[-1]}]\n" + "".join(re.findall(r"<a:t>(.*?)</a:t>", xml, re.S)))
    except Exception as e:
        return f"（读取文档失败：{e}）"
    text = "\n".join(parts).strip()
    return text[:limit]


def _resolve_path(raw):
    """把模型给的路径落成绝对路径：支持 ~、相对路径，以及 桌面/文档/下载 这类别名。"""
    p = str(raw or "").strip().strip('"').strip("'")
    if not p:
        return os.path.expanduser("~")
    home = os.path.expanduser("~")
    p = re.sub(r"[\\/]+", "/", p)   # 小模型常把反斜杠写重（\\\\Users\\\\li\\\\Desktop），折叠成单个 /
    low = p.lower()
    for alias, real in _HOME_ALIASES.items():
        if low == alias or low == alias + "/":
            return os.path.join(home, real)
        if low.startswith(alias + "/"):
            return os.path.join(home, real, p[len(alias) + 1:].replace("/", os.sep))
    p = os.path.expanduser(p)
    if os.path.isabs(p):
        return p
    # 相对路径 → 相对用户目录
    return os.path.join(home, p.replace("/", os.sep))


# 小模型偶尔把工具名写成别名/别称（date、shell…），映射到真工具，别让它编答案
TOOL_ALIASES = {
    "date": ("run_cmd", {"cmd": "date /t"}),
    "time": ("run_cmd", {"cmd": "time /t"}),
    "shell": ("run_cmd", None), "exec": ("run_cmd", None), "cmd": ("run_cmd", None),
    "bash": ("run_cmd", None), "terminal": ("run_cmd", None),
    "cat": ("read_file", None), "read": ("read_file", None), "read_text": ("read_file", None),
    "ls": ("list_dir", None), "dir": ("list_dir", None), "list": ("list_dir", None),
    "write": ("write_file", None), "fetch": ("web_fetch", None), "http_get": ("web_fetch", None),
    "memory": ("remember", None), "save_memory": ("remember", None),
    "screen": ("screenshot", None), "screen_shot": ("screenshot", None),
    "windows": ("list_window", None), "list_windows": ("list_window", None),
    "click": ("click_text", None),
}
_TOOL_NAMES = {t["function"]["name"] for t in TOOLS}


def _kill_tree(pid):
    """连孙进程一起杀掉（Windows 上 start 打开的新窗口会继承 stdout 管道，不杀树会一直卡住）。"""
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=10,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        pass


def _run_shell(cmd, cwd, timeout=60):
    """跑一条 cmd 命令，返回 (输出文本, timed_out)。

    和 subprocess.run(timeout=) 的关键差别：超时后把整个进程树（含 start 打开的新窗口）杀干净，
    再取已经拿到的部分输出。否则孙进程还握着 stdout 管道，communicate() 会永远等下去
    —— 界面就卡在「运行中」不动（start "QQ5" 这次就是）。
    """
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    p = subprocess.Popen(cmd, shell=True, cwd=cwd, stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
    try:
        out, err = p.communicate(timeout=timeout)
        return (_decode(out) + _decode(err)).strip(), False
    except subprocess.TimeoutExpired:
        _kill_tree(p.pid)
        try:
            out, err = p.communicate(timeout=3)
        except Exception:
            out, err = b"", b""
        return (_decode(out) + _decode(err)).strip(), True


def _desktop_path(name):
    """解析用户给的路径：绝对路径照用；只写文件名的，先看当前目录，再看桌面。"""
    if not name:
        return ""
    p = os.path.expanduser(str(name).strip().strip('"'))
    if os.path.isabs(p) and os.path.exists(p):
        return p
    try:
        cand = _resolve_path(p)
        if os.path.exists(cand):
            return cand
    except Exception:
        pass
    desk = os.path.join(os.path.expanduser("~"), "Desktop")
    cand = os.path.join(desk, os.path.basename(p))
    if os.path.exists(cand):
        return cand
    return p


def _fuzzy_find(name, exts, near=None):
    """小模型常把文件名猜错一点（"QQ5表格.csv" 其实是 "印尼QQ5白量目录.csv"）。
    同目录/桌面里按名字里的字母数字片段（如 QQ5）或中文片段找最像的那个文件。"""
    base = os.path.basename(str(name or "")).strip()
    stem, ext = os.path.splitext(base)
    tokens = [t for t in re.findall(r"[A-Za-z0-9]{2,}", stem)]
    cjk = [t for t in re.findall(r"[\u4e00-\u9fff]{2,}", stem)]
    dirs = [d for d in [os.path.dirname(near) if near else None,
                        os.path.join(os.path.expanduser("~"), "Desktop")] if d and os.path.isdir(d)]
    best = None
    for d in dirs:
        try:
            for f in os.listdir(d):
                if os.path.splitext(f)[1].lower() not in exts:
                    continue
                low = f.lower()
                score = sum(2 for t in tokens if t.lower() in low) + sum(1 for t in cjk if t in f)
                if score and (best is None or score > best[0]):
                    best = (score, os.path.join(d, f))
        except Exception:
            pass
    return best[1] if best else None


def _read_links(path):
    """从 xlsx / csv / txt 里把所有 http(s) 链接按出现顺序取出来（去重）。"""
    import zipfile
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xlsm"):
        text = _office_text(path, limit=2_000_000)
    elif ext in (".csv", ".txt"):
        raw = open(path, "rb").read()
        for enc in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                text = raw.decode(enc); break
            except Exception:
                text = raw.decode("utf-8", "replace")
    else:
        text = open(path, "r", encoding="utf-8", errors="replace").read()
    urls, seen = [], set()
    for u in re.findall(r"https?://[^\s\"\'<>,]+", text):
        u = u.rstrip(").,;")
        if u not in seen:
            seen.add(u); urls.append(u)
    return urls


def _fill_csv_links(links_file, csv_file, column="image_link"):
    import csv, datetime, shutil
    src = _desktop_path(links_file)
    dst = _desktop_path(csv_file)
    if not os.path.exists(src):
        return {"ok": False, "output": "找不到放链接的文件：" + str(links_file)}
    note = ""
    if not os.path.exists(dst):
        alt = _fuzzy_find(csv_file, (".csv",), near=src)
        if not alt:
            alt = _fuzzy_find(str(csv_file) + ".csv", (".csv",), near=src)
        if alt:
            note = f"（没找到 {os.path.basename(str(csv_file))}，按名字对到了 {os.path.basename(alt)}）"
            dst = alt
        else:
            return {"ok": False, "output": "找不到要填的 csv：" + str(csv_file)}
    column = (column or "image_link").strip()
    urls = _read_links(src)
    if not urls:
        return {"ok": False, "output": f"{os.path.basename(src)} 里没找到链接"}

    raw = open(dst, "rb").read()
    enc = "utf-8-sig"
    for e in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            raw.decode(e); enc = e; break
        except Exception:
            continue
    rows = list(csv.reader(raw.decode(enc).splitlines()))
    if not rows:
        return {"ok": False, "output": f"{os.path.basename(dst)} 是空的，没有表头"}
    header = rows[0]
    if column not in header:
        return {"ok": False, "output": "csv 里没有这一列：%s（现有列：%s）" % (column, ", ".join(header[:12]))}
    ci = header.index(column)
    data = [r for r in rows[1:] if any((c or "").strip() for c in r)]
    have = {((r[ci] if ci < len(r) else "") or "").strip() for r in data}
    todo = [u for u in urls if u not in have]
    if not todo:
        return {"ok": True, "output": f"{os.path.basename(dst)} 已经有这 {len(urls)} 条链接了，不用再填（共 {len(data)} 行）"}

    # 模板行 = 第一行数据（除链接列和 id 外的字段都照抄）
    tmpl = list(data[0]) if data else [""] * len(header)
    while len(tmpl) < len(header):
        tmpl.append("")
    # id 列的编号接着现有最大号往下排
    id_i = header.index("id") if "id" in header else -1
    nxt = 1
    if id_i >= 0:
        nums = [int(m.group(1)) for r in data if id_i < len(r)
                for m in [re.search(r"(\d+)\s*$", (r[id_i] or "").strip())] if m]
        if nums:
            nxt = max(nums) + 1
        prefix = re.sub(r"\d+\s*$", "", (data[-1][id_i] if data and id_i < len(data[-1]) else "") or "row-")
    else:
        prefix = ""
    new = []
    for u in todo:
        r = list(tmpl)
        r[ci] = u
        if id_i >= 0:
            r[id_i] = f"{prefix}{nxt}"; nxt += 1
        new.append(r)

    bak = dst + ".bak-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    shutil.copy2(dst, bak)
    with open(dst, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(data + new)
    first = new[0][id_i] if id_i >= 0 else "1"
    last = new[-1][id_i] if id_i >= 0 else str(len(new))
    return {"ok": True, "output": note + "已给 %s 补了 %d 行（%s ~ %s），原有 %d 行保留，改前备份在 %s"
                                   % (os.path.basename(dst), len(new), first, last, len(data), os.path.basename(bak))}


def run_tool(name, args, confirm=False):
    try:
        if name not in _TOOL_NAMES and name in TOOL_ALIASES:
            real, fixed = TOOL_ALIASES[name]
            args = fixed if fixed is not None else (args or {})
            name = real
        if name == "fill_csv_links":
            return _fill_csv_links(args.get("links_file") or args.get("source") or "",
                                   args.get("csv_file") or args.get("target") or "",
                                   args.get("column") or "image_link")

        if name == "run_cmd":
            cmd = str(args.get("cmd", "")).strip()
            if not cmd:
                return {"ok": False, "output": "空命令"}
            # dir /s 在 D: 这种大目录上会跑满 60 秒超时；去掉 /s 只列当前层
            if re.match(r"(?i)^\s*dir\b", cmd) and re.search(r"(?i)\s/s\b", cmd):
                cmd = re.sub(r"(?i)\s/s\b", "", cmd)
            low = cmd.lower()
            if any(d in low for d in DANGER) and not confirm:
                return _confirm("危险命令", cmd)
            cwd = args.get("cwd") or os.path.expanduser("~")
            # `start` 是开新窗口用的，不能等它、也不能接管道输出（窗口活着管道就一直开着）
            if re.match(r"(?i)^\s*start(\s|$)", cmd):
                rest = re.sub(r"(?i)^\s*start\s*", "", cmd).strip()
                # start "标题" 后面什么都没有 → 只会弹出一个空的 cmd 窗口，没意义
                if not rest or re.fullmatch(r'"[^"]*"', rest):
                    return {"ok": False, "output": "start 用法不对：start \"标题\" 后面还要跟要打开的程序或文件，"
                                                    "例如 start notepad 或 start \"\" \"C:\\path\\file.xlsx\""}
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                try:
                    subprocess.Popen(cmd, shell=True, cwd=cwd, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=flags)
                    return {"ok": True, "output": "已在后台启动（新窗口/程序已打开，不等它结束）"}
                except Exception as e:
                    return {"ok": False, "output": f"启动失败：{e}"}
            out, timed_out = _run_shell(cmd, cwd, timeout=60)
            if timed_out:
                return {"ok": False, "output": ("命令超过 60 秒没结束，已强制停止。" + (out[-1500:] if out else ""))}
            return {"ok": True, "output": out[-4000:] or "(无输出)"}

        if name == "read_file":
            p = _resolve_path(args.get("path", ""))
            if os.path.isdir(p):
                return {"ok": False, "output": f"{p} 是目录，用 list_dir"}
            ext = os.path.splitext(p)[1].lower()
            if ext in (".xlsx", ".xlsm", ".docx", ".pptx"):
                txt = _office_text(p)
                return {"ok": True, "output": txt or "（文档里没有读到文字）"}
            with open(p, "rb") as f:
                raw = f.read(200000)
            if ext in (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".ico"):
                return {"ok": True, "output": f"（这是图片文件 {os.path.basename(p)}，{os.path.getsize(p)} 字节；"
                                              "本地小模型看不了图片内容，只能说文件名和大小）"}
            if b"\x00" in raw[:4000]:
                return {"ok": True, "output": f"（这是二进制文件 {os.path.basename(p)}，{os.path.getsize(p)} 字节，不是文本，读不出文字）"}
            text = raw.decode("utf-8", "replace")
            return {"ok": True, "output": text[:8000] or "（这个文件是空的，0 字节，没有任何内容）"}

        if name == "write_file":
            p = _resolve_path(args.get("path", ""))
            if os.path.exists(p) and not confirm:
                return _confirm("覆盖文件", p)
            os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(args.get("content", ""))
            return {"ok": True, "output": "已写入 " + p}

        if name == "list_dir":
            p = _resolve_path(args.get("path", ""))
            rows = []
            with os.scandir(p) as it:
                for e in sorted(it, key=lambda x: (not x.is_dir(), x.name.lower()))[:200]:
                    size = "" if e.is_dir() else f"  {e.stat().st_size}B"
                    rows.append(("[目录] " if e.is_dir() else "      ") + e.name + size)
            return {"ok": True, "output": "\n".join(rows) or "(空目录)"}

        if name == "web_fetch":
            req = urllib.request.Request(args["url"], headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read(400000)
                charset = resp.headers.get_content_charset() or "utf-8"
            html = raw.decode(charset, "replace")
            text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S | re.I)
            text = re.sub(r"<[^>]+>", " ", text)
            text = re.sub(r"\s+", " ", text)
            return {"ok": True, "output": text.strip()[:8000] or "(空页面)"}

        if name == "remember":
            fact = str(args.get("fact", "")).strip()
            if fact:
                with open(MEM, "a", encoding="utf-8") as f:
                    f.write("- " + fact + "\n")
            return {"ok": True, "output": "已记住"}

        if name == "screenshot":
            if os.name != "nt":
                return {"ok": False, "output": "截屏只支持 Windows"}
            out = _run_ps(PS_SCREENSHOT)
            if os.path.exists(SCREEN):
                return {"ok": True, "output": "截图已保存: " + SCREEN + (f" ({out})" if out and "%" not in out else "")}
            return {"ok": False, "output": "截屏失败: " + (out or "未知错误")[:500]}

        if name == "screen_ocr":
            if os.name != "nt":
                return {"ok": False, "output": "屏幕 OCR 只支持 Windows"}
            img = os.path.join(DATA, "screen_full.png")
            out = _run_ps(PS_SCREEN_PNG.replace("__OUT__", img.replace("'", "''")), timeout=60)
            if not os.path.exists(img):
                return {"ok": False, "output": "截屏失败: " + (out or "")[:200]}
            up = os.path.join(DATA, "screen_ocr_up.png")
            scr = (PS_OCR.replace("__IMG__", img.replace("'", "''"))
                   .replace("__UP__", up.replace("'", "''"))
                   .replace("__SCALE__", "2.0").replace("$maxs = 3600", "$maxs = 4200"))
            txt = _run_ps(scr, timeout=90)
            for f in (up, img):
                try: os.remove(f)
                except Exception: pass
            if "NOENGINE" in txt:
                return {"ok": False, "output": "本机没有 Windows OCR 语言包（需安装 zh-CN OCR；管理员 PowerShell: Add-WindowsCapability -Online -Name Language.OCR~~~zh-CN~0.0.1.0）"}
            lines = []
            for ln in txt.splitlines():
                if ln.startswith("LINE|"):
                    parts = ln.split("|", 3)
                    if len(parts) == 4 and parts[3].strip():
                        lines.append((int(parts[2]), int(parts[1]), parts[3].strip()))
            if not lines:
                return {"ok": True, "output": "（屏幕上没读到文字；可能全是图片/空白窗口）"}
            lines.sort(key=lambda t: (t[0] // 14, t[1]))   # 自上而下、同行走左→右
            body = "\n".join("%d|%d|%s" % (x, y, t) for y, x, t in lines[:70])
            return {"ok": True, "output": "屏幕文字（x|y|内容，原始屏幕坐标）：\n" + body}

        if name == "list_window":
            if os.name != "nt":
                return {"ok": False, "output": "仅支持 Windows"}
            out = _run_ps(PS_UI_WALK)
            win, items, clock = "", [], ""
            for line in out.splitlines():
                if line.startswith("WINDOW|"):
                    win = line[7:].strip()
                elif line.startswith("ITEM|"):
                    v = line[5:].strip()
                    if v and v not in items:
                        items.append(v)
                elif line.startswith("CLOCK|"):
                    clock = line[6:].strip()
            head = f"窗口: {win}\n" if win else ""
            body = head + ("、".join(items)[:2000] or "(没读到可点击控件)")
            if clock:
                body += "\n任务栏时钟: " + clock
            return {"ok": True, "output": body}

        if name == "click_text":
            if os.name != "nt":
                return {"ok": False, "output": "仅支持 Windows"}
            target = str(args.get("name", "")).replace("'", "''")
            if not target:
                return {"ok": False, "output": "缺少控件名称"}
            out = _run_ps(PS_UI_CLICK.replace("__TARGET__", target))
            if out.startswith("NOTFOUND"):
                return {"ok": True, "output": "没找到控件: " + args.get("name", "")}
            if out.startswith("OK|"):
                parts = out.split("|")
                nm = parts[1] if len(parts) > 1 else ""
                invoked = parts[2].strip().lower() == "true" if len(parts) > 2 else False
                return {"ok": True, "output": ("已点击 " if invoked else "已聚焦 ") + nm}
            return {"ok": False, "output": "点击失败: " + out[:500]}

        return {"ok": False, "output": "没有叫 %s 的工具。可用工具：%s" % (name, "、".join(sorted(_TOOL_NAMES)))}
    except subprocess.TimeoutExpired:
        return {"ok": False, "output": "命令超时（60 秒）"}
    except Exception as e:
        return {"ok": False, "output": f"{type(e).__name__}: {e}"}


# ---------------------------------------------------------------- LLM

def _request(cfg, messages, tools, stream=True):
    payload = {"model": cfg["model"], "messages": messages}
    if tools:
        payload["tools"] = tools
    if stream:
        payload["stream"] = True
    req = urllib.request.Request(
        cfg["base"].rstrip("/") + "/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + cfg["key"]})
    return req


class _TextFilter:
    """把流式文本里的 <tool_call>…</tool_call> 块扣住不发，只放行正文。

    本地小模型按 system 里的【可用工具】协议输出 <tool_call> 文本，
    这段不能给前端看到，但完整内容要留在缓冲里交给 _finalize_msg 解析成 tool_calls。
    """

    def __init__(self, on_delta):
        self.on_delta = on_delta
        self.buf = ""
        self.pos = 0
        self.inside = False

    def feed(self, piece):
        self.buf += piece
        self._drain(False)

    def finish(self):
        self._drain(True)

    def _drain(self, finished):
        buf, i, inside = self.buf, self.pos, self.inside
        out = []
        while True:
            if inside:
                j = buf.find("</tool_call>", i)
                if j < 0:
                    if finished:
                        i = len(buf)
                    break
                i = j + len("</tool_call>")
                inside = False
                continue
            j = buf.find("<tool_call", i)
            if j < 0:
                end = len(buf)
                if not finished:
                    k = buf.rfind("<", i)
                    if k >= 0 and len(buf) - k < 14:
                        end = k  # 末尾可能是半个标签，先留着
                out.append(buf[i:end])
                i = end
                break
            out.append(buf[i:j])
            i = j
            close = buf.find(">", i)
            if close < 0:
                if not finished:
                    break
                out.append(buf[i:])
                i = len(buf)
                break
            inside = True
            i = close + 1
        self.pos, self.inside = i, inside
        text = "".join(out)
        if text:
            self.on_delta(text)


def is_ollama_base(base):
    """本地 Ollama 的 OpenAI 兼容地址（:11434/v1）→ 走原生 /api/chat。

    原生接口能传 think:false（关掉 Qwen3 的思考通道，避免 reasoning 泄进正文），
    工具调用也会以结构化 tool_calls 返回，而不是让模型往文本里写 <tool_call>。
    """
    b = (base or "").strip().lower()
    return ":11434" in b or b.endswith("/api/chat")


def _ollama_url(base, path):
    b = (base or "").rstrip("/")
    if b.endswith("/v1"):
        b = b[:-3]
    if b.endswith("/api/chat"):
        return b
    return b + path


def local_models():
    """本机 Ollama 里已装的模型（给模型菜单列出来），失败返回 []。"""
    try:
        base = get_cfg().get("base") or ""
        url = _ollama_url(base, "/api/tags") if is_ollama_base(base) else "http://127.0.0.1:11434/api/tags"
        with urllib.request.urlopen(url, timeout=3) as r:
            data = json.loads(r.read().decode("utf-8", "ignore"))
        out = []
        for m in data.get("models") or []:
            name = m.get("name") or ""
            if not name:
                continue
            out.append({"name": name, "size": m.get("size") or 0,
                        "modified": m.get("modified_at") or ""})
        return out
    except Exception:
        return []


def _ollama_tool_calls(tcs):
    """Ollama 的 tool_calls（arguments 是 dict）→ OpenAI 兼容格式（arguments 是 JSON 串）。"""
    out = []
    for i, tc in enumerate(tcs or []):
        fn = tc.get("function") or {}
        args = fn.get("arguments")
        if not isinstance(args, str):
            args = json.dumps(args if isinstance(args, dict) else {}, ensure_ascii=False)
        out.append({
            "id": tc.get("id") or ("call_" + uuid.uuid4().hex[:8]), "type": "function",
            "function": {"name": fn.get("name", ""), "arguments": args},
        })
    return out


def _ollama_chat(cfg, messages, tools, on_delta=None):
    """原生 Ollama /api/chat，think=False。on_delta 不为 None 时走流式。"""
    url = _ollama_url(cfg["base"], "/api/chat")
    stream = on_delta is not None
    payload = {"model": cfg["model"], "messages": messages, "stream": bool(stream), "think": False,
               "options": {"num_ctx": int(cfg.get("num_ctx") or 16384), "num_predict": 512}}
    if tools:
        payload["tools"] = tools
    req = urllib.request.Request(url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    content, tcs = "", []
    with urllib.request.urlopen(req, timeout=300) as resp:
        if not stream:
            data = json.loads(resp.read().decode("utf-8", "replace"))
            m = data.get("message") or {}
            return {"role": "assistant", "content": m.get("content") or "",
                    "tool_calls": _ollama_tool_calls(m.get("tool_calls"))}
        for raw in resp:
            raw = raw.strip()
            if not raw:
                continue
            try:
                chunk = json.loads(raw.decode("utf-8", "replace"))
            except Exception:
                continue
            if chunk.get("error"):
                raise RuntimeError(str(chunk["error"]))
            m = chunk.get("message") or {}
            piece = m.get("content") or ""
            if piece:
                content += piece
                on_delta(piece)
            tcs.extend(m.get("tool_calls") or [])
            if chunk.get("done"):
                break
    return {"role": "assistant", "content": content, "tool_calls": _ollama_tool_calls(tcs)}


_TOOL_CALL_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)


_DELIB_RE = re.compile(r"(好的[,，]\s*(先生|用户)|用户(问|让|想|说)|首先|我先|我需要|我得|我应该|让我(先|来)|我这边先|确认一下)")
_DELIB_START_RE = re.compile(r"^\s*(用户|好的[,，]\s*用户|让我|首先|我需要|我应该|我得|我先|现在用户)")


def _looks_like_deliberation(text):
    """整段回复像「内心独白」而不是对先生说的话（以 用户/让我/首先… 开头）。"""
    t = (text or "").strip()
    if not t:
        return False
    return bool(_DELIB_START_RE.search(t))


def _strip_deliberation(text):
    """小模型偶尔把「内心独白」当第一段吐出来（"好的，用户问…所以我应该…。\n先生，答案是…"）。

    只有多段、且首段明显是自述分析（含 用户/我得/首先/我应该…）时才丢掉首段，避免误删正常回复。
    """
    t = (text or "").strip()
    parts = [p for p in re.split(r"\n+", t) if p.strip()]
    if len(parts) < 2:
        # 同一段里也可能是「…。先生，…。」这种，按句分
        if _DELIB_RE.search(t) and "用户" in t and "。" in t:
            segs = re.split(r"(?<=。)", t)
            rest = [s for s in segs[1:] if s.strip() and not _DELIB_RE.search(s)]
            if rest and len("".join(rest)) >= 6:
                return "".join(rest).strip()
        return t
    first = parts[0]
    if _DELIB_RE.search(first) and (("用户" in first) or ("首先" in first) or ("我得" in first) or ("我应该" in first)):
        return "\n".join(parts[1:]).strip()
    return t


def _collapse_repeat(text):
    """小模型常把同一句回答重复两遍（"先生，好了。\n先生，好了。"）——折叠成一遍。

    两次的说法常略有不同（"好的，先生，X。\n先生，X 还…"），所以先做精确匹配，
    再按行用相似度判断（SequenceMatcher > 0.62 只留第一行）。
    """
    import difflib
    t = (text or "").strip()
    lines = t.split("\n")
    n = len(lines)
    if n >= 2 and n % 2 == 0 and lines[: n // 2] == lines[n // 2:]:
        return "\n".join(lines[: n // 2])
    if len(t) >= 8 and len(t) % 2 == 0 and t[: len(t) // 2] == t[len(t) // 2:]:
        return t[: len(t) // 2]
    if n >= 2:
        first = lines[0].strip()
        rest = [l for l in lines[1:] if l.strip()]
        if first and rest and all(difflib.SequenceMatcher(None, first, l.strip()).ratio() > 0.62 for l in rest):
            return lines[0]
    return text


def parse_text_tool_calls(text):
    """抠出文本形式的工具调用（小模型不会返回结构化 tool_calls 时的兜底）。

    有的本地模型（Ollama 上的 jarvis-brain 等）把调用写成
    <tool_call>{"name": "run_cmd", "arguments": {"cmd": "..."}}</tool_call>
    当普通文本吐出来。这里解析成 (干净正文, [(name, args), ...])。
    """
    text = text or ""
    out = []
    for m in _TOOL_CALL_RE.finditer(text):
        try:
            obj = json.loads(m.group(1))
        except Exception:
            continue
        fn = obj.get("function") if isinstance(obj.get("function"), dict) else {}
        name = obj.get("name") or fn.get("name")
        args = obj.get("arguments", fn.get("arguments"))
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except Exception:
                args = {}
        if name:
            out.append((str(name), args if isinstance(args, dict) else {}))
    return _TOOL_CALL_RE.sub("", text).strip(), out


def _finalize_msg(msg, on_delta, streamed=False):
    """统一收尾：content 为空时用 reasoning 兜底；<tool_call> 文本转成结构化 tool_calls。"""
    raw = msg.get("content") or msg.get("reasoning") or msg.get("reasoning_content") or ""
    clean, parsed = parse_text_tool_calls(raw)
    if msg.get("tool_calls"):
        # 已有结构化调用：正文里若混着 XML，也清掉
        msg["content"] = clean
    elif parsed:
        msg["content"] = clean
        msg["tool_calls"] = [{
            "id": "call_" + uuid.uuid4().hex[:8], "type": "function",
            "function": {"name": n, "arguments": json.dumps(a, ensure_ascii=False)},
        } for n, a in parsed]
    else:
        # 解析失败（小模型 JSON 写坏）：至少别把 <tool_call> 块显示在正文里
        msg["content"] = re.sub(r"<tool_call>.*?</tool_call>", "", raw, flags=re.S).strip()
    if msg.get("content"):
        if _looks_like_deliberation(msg["content"]):
            msg["_delib"] = True
        msg["content"] = _collapse_repeat(_strip_deliberation(msg["content"]))
    if msg.get("content") and not streamed:
        on_delta(msg["content"])
    return msg


def llm_stream(cfg, messages, on_delta):
    """流式调一次模型，累计 content 与 tool_calls，返回完整 assistant message。

    本地 Ollama 走原生 /api/chat + think:false：思考通道关闭，工具调用是结构化
    tool_calls，不会把分析文字或 <tool_call> 文本泄进正文。
    云端 OpenAI 兼容接口走下面的 SSE 解析；同样兼容 reasoning 字段和文本式工具调用。
    """
    if is_ollama_base(cfg.get("base")) and os.environ.get("SANQIU_OPENAI_COMPAT") != "1":
        try:
            # 不传 tools：靠 system 里的【可用工具】协议让模型写 <tool_call> 文本块，
            # 这样训练（无 <tools> 模板块，序列短一半）和推理是同一套格式。
            native_tools = TOOLS if os.environ.get("SANQIU_OLLAMA_TOOLS") == "1" else None
            filt = _TextFilter(on_delta)
            msg = _ollama_chat(cfg, messages, native_tools, filt.feed)
            filt.finish()
            return _finalize_msg(msg, on_delta, streamed=True)
        except urllib.error.HTTPError as e:
            if e.code not in (400, 404):
                raise
            # 404/400：就当它不支持原生接口，退回 OpenAI 兼容路径
        except urllib.error.URLError:
            raise
    req = _request(cfg, messages, TOOLS, stream=True)
    content = ""
    reasoning = ""
    calls = {}  # index -> {id, name, arguments}
    state = {"content": {"pos": 0, "in_call": False}, "reasoning": {"pos": 0, "in_call": False}}

    def emit_text(key, buf, finished=False):
        """把 buf 里还没发的部分流出去；<tool_call>…</tool_call> 这段扣住不发。"""
        st = state[key]
        i, inside = st["pos"], st["in_call"]
        out = ""
        while True:
            if inside:
                j = buf.find("</tool_call>", i)
                if j < 0:
                    if finished:
                        i = len(buf)
                    break
                i = j + len("</tool_call>")
                inside = False
                continue
            j = buf.find("<tool_call", i)
            if j < 0:
                end = len(buf)
                if not finished:
                    k = buf.rfind("<", i)
                    if k >= 0 and len(buf) - k < 14:
                        end = k  # 末尾可能是半个标签，先留着
                out += buf[i:end]
                i = end
                break
            out += buf[i:j]
            i = j
            close = buf.find(">", i)
            if close < 0:
                if not finished:
                    break
                out += buf[i:]
                i = len(buf)
                break
            inside = True
            i = close + 1
        st["pos"] = i
        st["in_call"] = inside
        if out:
            on_delta(out)
    with urllib.request.urlopen(req, timeout=300) as resp:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "text/event-stream" not in ctype:
            # 上游不支持流式，按普通 JSON 处理
            raw = resp.read().decode("utf-8", "replace")
            try:
                msg = json.loads(raw)["choices"][0]["message"]
            except Exception:
                raise RuntimeError("接口返回不是预期格式：" + raw[:200])
            return _finalize_msg(msg, on_delta)
        while True:
            line = resp.readline()
            if not line:
                break
            line = line.strip()
            if not line or line.startswith(b":"):
                continue
            if not line.startswith(b"data:"):
                continue
            data = line[5:].strip()
            if data == b"[DONE]":
                break
            try:
                chunk = json.loads(data.decode("utf-8", "replace"))
            except Exception:
                continue
            if chunk.get("error"):
                raise RuntimeError(str(chunk["error"].get("message") or chunk["error"]))
            choices = chunk.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}
            if delta.get("content"):
                content += delta["content"]
                emit_text("content", content)
            elif delta.get("reasoning") or delta.get("reasoning_content"):
                piece = delta.get("reasoning") or delta.get("reasoning_content") or ""
                reasoning += piece
                emit_text("reasoning", reasoning)
            for tc in delta.get("tool_calls") or []:
                idx = tc.get("index", 0)
                slot = calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                if tc.get("id"):
                    slot["id"] = tc["id"]
                fn = tc.get("function") or {}
                if fn.get("name"):
                    slot["name"] += fn["name"]
                if fn.get("arguments"):
                    slot["arguments"] += fn["arguments"]
    emit_text("content", content, finished=True)
    emit_text("reasoning", reasoning, finished=True)
    if not content and reasoning:
        content = reasoning
    msg = {"role": "assistant", "content": content}
    if calls:
        msg["tool_calls"] = [{
            "id": calls[i]["id"] or ("call_" + uuid.uuid4().hex[:8]),
            "type": "function",
            "function": {"name": calls[i]["name"], "arguments": calls[i]["arguments"] or "{}"},
        } for i in sorted(calls)]
    return _finalize_msg(msg, on_delta, streamed=True)


def llm_simple(cfg, messages):
    if is_ollama_base(cfg.get("base")) and os.environ.get("SANQIU_OPENAI_COMPAT") != "1":
        try:
            return _ollama_chat(cfg, messages, None)
        except urllib.error.HTTPError as e:
            if e.code not in (400, 404):
                raise
    req = _request(cfg, messages, None, stream=False)
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8"))["choices"][0]["message"]


# ---------------------------------------------------------------- agent loop

PENDING = {}  # confirm_id -> {"messages": [...], "queue": [...], "at": ts}


def visible(messages):
    """给前端存的会话历史：只留 user/assistant 的纯文本（去掉残留的 <tool_call> 片段）。"""
    out = []
    for m in messages:
        if m.get("role") in ("user", "assistant") and (m.get("content") or "").strip():
            text = re.split(r"<tool_call", m["content"])[0].strip()
            if m.get("role") == "assistant":
                text = _collapse_repeat(text).strip()
            if text:
                out.append({"role": m["role"], "content": text})
    return out


def _tk(name, args):
    """工具调用的去重键：忽略空的/默认参数，避免模型加个空 cwd 就当成新调用。"""
    clean = {k: v for k, v in (args or {}).items() if v not in ("", None, {}, [])}
    return (name, json.dumps(clean, sort_keys=True, ensure_ascii=False))


def agent_turn(cfg, messages, emit, confirm=False, confirm_id=None):
    """跑一轮 agent，事件通过 emit(dict) 发出去。"""
    queue = None
    if confirm_id and confirm_id in PENDING:
        staged = PENDING.pop(confirm_id)
        messages = staged["messages"]
        queue = staged["queue"]
        confirm = True

    executed = {}   # (name, args) -> 上次的 output；小模型常把同一个调用反复吐出来
    dup_rounds = 0
    nudge_used = False

    # 确认续跑（queue 来自 PENDING）时，下一次问模型前先 delta_reset，清掉确认卡片前面的旧文字
    first_iter = queue is None
    for _ in range(12):
        if queue is None:
            if not first_iter:
                # 执行完工具再问模型时，让前端清掉上一轮那段文字（只留这轮的回答）
                emit({"type": "delta_reset"})
            first_iter = False
            msg = llm_stream(cfg, messages, lambda t: emit({"type": "delta", "text": t}))
            messages.append(msg)
            tcs = msg.get("tool_calls") or []
            if not tcs:
                content = msg.get("content") or ""
                delib = bool(msg.pop("_delib", False))
                # 小模型偶尔把内心独白当回复（"用户提供的文件是…，所以…"）：让模型重答一次
                if (delib or _looks_like_deliberation(content)) and not nudge_used:
                    nudge_used = True
                    emit({"type": "delta_reset"})
                    mm = messages[:-1] + [{"role": "user", "content": "请直接用一两句话回答先生，不要写分析过程"}]
                    msg2 = llm_stream(cfg, mm, lambda t: emit({"type": "delta", "text": t}))
                    c2 = (msg2.get("content") or "").strip()
                    if c2 and not _looks_like_deliberation(c2) and not (msg2.get("tool_calls") or []):
                        messages[-1] = {"role": "assistant", "content": c2}
                        emit({"type": "done", "history": visible(messages)})
                        return
                    messages[-1] = {"role": "assistant", "content": _strip_deliberation(content)}
                emit({"type": "done", "history": visible(messages)})
                return
            queue = []
            seen_q = set()
            for call in tcs:
                fn = call.get("function", {})
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except Exception:
                    args = {}
                name = fn.get("name", "")
                k = _tk(name, args)
                if k in seen_q:      # 同一条消息里重复的调用只留一条
                    continue
                seen_q.add(k)
                queue.append((name, args, call["id"]))
            # 全是重复调用：说明模型在原地打转，别再调了
            keys = [_tk(n, a) for n, a, _ in queue]
            if all(k in executed for k in keys):
                dup_rounds += 1
                if dup_rounds >= 2:
                    # 连续两轮都在要同一个已经执行过的调用：模型卡住了，把结果直接给它收尾
                    last = executed[keys[0]]
                    emit({"type": "done", "history": visible(messages),
                          "note": "同一条工具调用模型重复要求，已停止：" + str(last)[:200]})
                    return
                # 第一轮重复：走下面的循环返回「已执行过，结果同上」，再给模型一次机会回答

        pending = None
        for i, (name, args, cid) in enumerate(queue):
            key = _tk(name, args)
            if key in executed:
                # 小模型重复要同一条调用：不再多画一张工具卡片，直接把上次结果回给它
                out = "（这一条本轮已执行过，结果同上）" + str(executed[key])[:500]
                messages.append({"role": "tool", "tool_call_id": cid, "content": out})
                continue
            emit({"type": "tool", "id": cid, "name": name, "args": args})
            res = run_tool(name, args, confirm)
            if res.get("need_confirm"):
                pending = (i, cid, res)
                break
            executed[key] = res.get("output", "")
            messages.append({"role": "tool", "tool_call_id": cid, "content": res.get("output", "")})
            emit({"type": "tool_result", "id": cid, "ok": bool(res.get("ok")),
                  "output": res.get("output", "")})
        if pending:
            i, cid, res = pending
            pid = uuid.uuid4().hex[:10]
            PENDING[pid] = {"messages": messages, "queue": queue[i:], "at": time.time()}
            for k in [k for k, v in PENDING.items() if time.time() - v["at"] > 900]:
                PENDING.pop(k, None)
            emit({"type": "tool_result", "id": cid, "ok": False, "confirm": True,
                  "output": res["prompt"]})
            emit({"type": "confirm", "prompt": res["prompt"], "confirm_id": pid,
                  "history": visible(messages)})
            return
        queue = None
    emit({"type": "done", "history": visible(messages), "note": "工具轮次用完了，先生。"})


# ---------------------------------------------------------------- HTTP

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path, ctype):
        try:
            with open(path, "rb") as f:
                self._send(200, f.read(), ctype)
        except Exception:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    def do_GET(self):
        p = self.path.split("?")[0]
        if p in ("/", "/index.html"):
            return self._file(os.path.join(HERE, "index.html"), "text/html; charset=utf-8")
        if p == "/app.css":
            return self._file(os.path.join(HERE, "app.css"), "text/css; charset=utf-8")
        if p == "/app.js":
            return self._file(os.path.join(HERE, "app.js"), "text/javascript; charset=utf-8")
        if p == "/logo.png":
            return self._file(os.path.join(HERE, "logo.png"), "image/png")
        if p == "/icon.ico":
            return self._file(os.path.join(HERE, "icon.ico"), "image/x-icon")
        if p == "/screen.jpg":
            return self._file(SCREEN, "image/jpeg")
        if p == "/api/ping":
            return self._send(200, {"ok": True, "time": time.time()})
        if p == "/api/models":
            return self._send(200, {"models": local_models()})
        if p == "/api/state":
            cfg = get_cfg()
            skills = []
            if os.path.isdir(SKILLS):
                for f in sorted(os.listdir(SKILLS)):
                    if f.endswith(".md"):
                        try:
                            with open(os.path.join(SKILLS, f), encoding="utf-8") as fh:
                                skills.append({"name": f[:-3], "text": fh.read()})
                        except Exception:
                            pass
            mem = ""
            if os.path.exists(MEM):
                with open(MEM, encoding="utf-8") as f:
                    mem = f.read()
            return self._send(200, {
                "cfg": {"base": cfg["base"], "model": cfg["model"], "theme": cfg.get("theme", "dark")},
                "has_key": key_ok(cfg),
                "sessions": load_json(SESS, []),
                "skills": skills,
                "memory": mem,
                "tools": [{"name": t["function"]["name"], "desc": t["function"]["description"]} for t in TOOLS],
                "data_dir": DATA,
            })
        return self._send(404, {"error": "not found"})

    def _sse(self, data):
        return ("data: " + json.dumps(data, ensure_ascii=False) + "\n\n").encode("utf-8")

    def do_POST(self):
        p = self.path.split("?")[0]
        try:
            n = int(self.headers.get("Content-Length") or 0)
            data = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:
            data = {}

        if p == "/api/config":
            cfg = get_cfg()
            for k in ("base", "model", "key", "theme"):
                v = data.get(k)
                if k == "key" and not v:
                    continue  # 留空表示不改
                if isinstance(v, str):
                    cfg[k] = v.strip()
            save_json(CFG, cfg)
            return self._send(200, {"ok": True})

        if p == "/api/test":
            cfg = get_cfg()
            for k in ("key", "base", "model"):
                if data.get(k):
                    cfg[k] = str(data[k]).strip()
            if not key_ok(cfg):
                return self._send(200, {"ok": False, "error": "还没填 API Key"})
            try:
                reply = llm_simple(cfg, [{"role": "user", "content": "ping，请只回复 pong"}])
                return self._send(200, {"ok": True, "reply": (reply.get("content") or "")[:80]})
            except Exception as e:
                return self._send(200, {"ok": False, "error": str(e)})

        if p == "/api/sessions":
            save_json(SESS, (data.get("sessions") or [])[:60])
            return self._send(200, {"ok": True})

        if p == "/api/chat":
            cfg = get_cfg()
            if not key_ok(cfg):
                return self._send(200, {"error": "没填 API Key，请点左下角「设置」"})
            if data.get("confirm_id"):
                messages = []
            else:
                msgs = [m for m in data.get("messages", []) if m.get("role") in ("user", "assistant")]
                messages = [{"role": "system", "content": system_prompt(is_ollama_base(cfg.get("base")))}] + msgs
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

            def emit(ev):
                try:
                    self.wfile.write(self._sse(ev))
                    self.wfile.flush()
                except Exception:
                    pass

            try:
                agent_turn(cfg, messages, emit, bool(data.get("confirm")), data.get("confirm_id"))
            except Exception as e:
                emit({"type": "error", "error": _err_text(e)})
            return

        return self._send(404, {"error": "not found"})


MODEL_RELEASES = "https://github.com/qq996741212/jarvis-brain/releases"


def _err_text(e):
    """把常见错误补一句人话提示：特别是本地 Ollama 没装对应模型时。"""
    msg = "%s: %s" % (type(e).__name__, e)
    low = msg.lower()
    if "not found" in low and ("model" in low or "404" in low):
        return (msg + "\n（本机 Ollama 里没有这个模型？跑 `python fetch_model.py` 会下载公开版 GGUF 并注册为 jarvis-brain；"
                "公开版在 %s 里 tag 为 model-vN 的那个 release）" % MODEL_RELEASES)
    return msg


def main():
    print("三秋 -> http://127.0.0.1:%d  (data: %s)" % (PORT, DATA), flush=True)
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    srv.daemon_threads = True
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
