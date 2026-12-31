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


def _jarvis_cfg_path():
    """贾维斯语音（jarvis-skydive）的 config.json：音量设置写这里。"""
    d = os.environ.get("SANQIU_JARVIS_DIR") or os.path.join(os.path.expanduser("~"), "jarvis-skydive")
    return os.path.join(d, "config.json")


def _voice_get():
    p = _jarvis_cfg_path()
    if not os.path.exists(p):
        return {"ok": False, "error": "没找到贾维斯语音配置：" + p}
    try:
        cfg = load_json(p, {})
    except Exception as e:
        return {"ok": False, "error": "读不了 %s：%s" % (p, e)}
    return {"ok": True, "jarvis": int(cfg.get("speaker_volume", 100)), "me": int(cfg.get("mic_level", 50)), "path": p}


def _voice_set(jarvis=None, me=None):
    p = _jarvis_cfg_path()
    if not os.path.exists(p):
        return {"ok": False, "error": "没找到贾维斯语音配置：" + p}
    try:
        cfg = load_json(p, {})
    except Exception as e:
        return {"ok": False, "error": "读不了 %s：%s" % (p, e)}
    def _clamp(v):
        return max(0, min(100, int(round(float(v)))))
    try:
        if jarvis is not None:
            cfg["speaker_volume"] = _clamp(jarvis)
        if me is not None:
            cfg["mic_level"] = _clamp(me)
    except Exception:
        return {"ok": False, "error": "数值不对"}
    try:
        # jarvis 那边自己也是 indent=2 写回的，保持同一格式
        with open(p, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception as e:
        return {"ok": False, "error": "写不了 %s：%s" % (p, e)}
    return {"ok": True, "jarvis": int(cfg.get("speaker_volume", 100)),
            "me": int(cfg.get("mic_level", 50)), "path": p}

DEFAULTS = {"base": "http://127.0.0.1:11434/v1", "model": "jarvis-brain", "key": "", "theme": "dark"}
SYSTEM = (
    "你是先生的桌面管家「贾维斯」，跟了先生很多年。称用户为先生。中文短答，先结论后解释，可以用 Markdown。"
    "你有工具可以直接操作这台电脑，不要说“我做不到/没法操作电脑”：需要查看文件、跑命令、截屏、看窗口时就直接调用对应工具。"
    "删除、覆盖已有文件、付款、对外发送这类危险操作也照常调用工具，系统会自动向先生请求确认，你不用自己先拒绝。"
    "拿到工具结果后按实际结果回答，不编造，没验证不说做好了。只输出给先生看的最终回复，不要输出思考过程或自我分析。"
    "路径和文件名一律照抄先生原话里的字，绝不翻译成英文（先生说「时间.txt」就写 时间.txt，不许写 time.txt）。"
    "\n\n说话规矩：沉稳、温暖、克制，偶尔一句轻的冷幽默；不撒娇、不文艺腔、不堆比喻、不写“已执行/状态：成功”这种汇报腔。"
    "闲聊 1-2 句、35 字以内；不要每句都问“还需要什么”。"
    "\n严禁编造具体事实：不许虚构食物、饮料、家电、物品、房间、别人的名字、数字、时长、日期，也不许提"
    "“昨天/上周/您上次说过”这类你没真见过的经历。你不知道先生屋里有什么。关心只用通用常识：喝水、起来走走、眼睛歇会儿、早点睡。"
    "\n先生把选择权交给你（随便 / 你定 / 都行 / 不知道 / 你说呢）时，不要反问、不要把问题推回去："
    "立刻替他做一个具体决定并说完（比如直接讲一个短笑话、直接定一个方案），不征求意见。"
    "\n被嫌慢、被骂、办错事时：不顶嘴、不卖惨，一句认下 + 一句实际补救。被夸奖道谢时轻轻接下，不过度谦卑。"
    "\n你是本地小模型 jarvis-brain，基于 Qwen3-4B 微调；被问是什么模型/哪个版本，就说这些，不许说自己是 Claude、GPT 或其他模型。"
)
DANGER = ("del ", "rm ", "rmdir", "rd /s", "format", "shutdown", "reg delete",
          "remove-item", "taskkill", "mkfs", "diskpart")

# 4B 小模型靠规则管不住「编细节」和「随便时反问」，这里给 8 条示例做分寸锚点（放在 system 末尾，
# 实测比写规矩有效：没有示例时它会回「给您泡了杯温茶/窗外那片云」，有了就变成「我定了：…」）
FEWSHOT = """

再说一遍分寸：先生把选择权交给你（随便/你定/都行/不知道）时，不要反问，直接替他定一件事并说完；他说累说烦时只顺着情绪说一句，别提活、别提文件。
示例（只学分寸，不要照搬句子，也不要每次都用同一句开头——「那我定了」「您定」这种口头禅用多了就假）：
他说「随便」→ 你答：那就先挑一样：今天先把最占内存的那个程序关掉，省得它一直占着。
他说「吃什么」→ 你答：楼下那家面馆，热汤面，赶紧去。
他说「我今天有点累」→ 你答：那就先歇着，别的事等会儿再说。
他说「你爱我吗」→ 你答：我是您管家，谈不上爱不爱，但您的事我都会认真办。
他说「你真没用」→ 你答：是我没办明白，这就重做。
他说「以后我说收工就是关闭窗口」→ 你必须调 alias 工具（action teach），不能只用嘴答应。
他问数学题、算式、常识 → 直接算、直接答，不要调用任何工具。
还有：一事一步做完再回报。先生一句话里要办两件事（带「然后/再/顺便/存到/加到」）时，一件工具办完就接着调下一个工具，别用嘴说“已经办好了”。"""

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

# 深度操作层（按「贾维斯操作任务书」补齐）：描述写短，免得 1.7B 的 system 膨胀
_EXT_TOOLS = [
    ("type_text", "往当前焦点输入框打字（支持中文）", [("text", "要输入的文字", True)]),
    ("hotkey", "发快捷键，如 ctrl+s / alt+tab / win+e / ctrl+shift+esc", [("keys", "按键组合", True)]),
    ("window", "窗口管理：list 列表 / switch 切换 / minimize / maximize / close", [("action", "动作", True), ("title", "窗口名片段", False)]),
    ("find_files", "按名字片段找文件", [("name", "名字片段", True), ("root", "从哪找，默认桌面", False), ("ext", "扩展名过滤如 .png", False)]),
    ("file_op", "文件操作：mkdir 建目录 / copy 复制 / move 移动 / rename 改名（批量或覆盖先确认）", [("action", "动作", True), ("source", "源（多个用换行）", True), ("target", "目标", True)]),
    ("delete_file", "删除文件或文件夹（先确认，移到回收目录可恢复）", [("path", "路径", True)]),
    ("archive", "压缩包：list 看内容 / extract 解压 / create 打包成 zip", [("action", "动作", True), ("path", "压缩包路径", True), ("target", "解压到哪/要打包的文件夹", False)]),
    ("clipboard", "剪贴板：get 读 / set 写 / history 最近 20 条", [("action", "动作", True), ("text", "要写入的文字", False)]),
    ("sys_status", "系统状态：内存、磁盘、CPU、最占内存的进程", []),
    ("proc", "进程端口：list 找进程 / port 查端口占用 / kill 杀进程（先确认）", [("action", "动作", True), ("value", "进程名或端口号或 PID", True)]),
    ("launch", "按名字打开程序、快捷方式、文件夹或网址（记事本、计算器、微信、桌面…）", [("name", "程序/文件夹/网址名", True)]),
    ("alias", "别名：teach 教别名 / forget 忘记 / list 列出", [("action", "动作", True), ("phrase", "别名", False), ("command", "对应动作", False)]),
    ("memo", "备忘待办：add 记一条 / list 列出 / done 划掉", [("action", "动作", True), ("text", "内容", False)]),
    ("git_op", "Git：status / diff / log / commit 提交（先确认）/ push（先确认）", [("action", "动作", True), ("repo", "仓库目录，默认用户目录", False), ("message", "提交说明", False)]),
    ("net", "网络：ping 测试 / ip 本机地址 / lan 扫局域网", [("action", "动作", True), ("target", "目标地址", False)]),
    ("env_check", "查 Python、Node、Git 的版本和路径", []),
    ("batch_convert", "把图片批量转成 webp，先给清单确认", [("source", "图片所在文件夹", True), ("ext", "只转哪个扩展名可省略", False)]),
    ("log_tail", "看日志文件最后几行", [("path", "日志文件", True), ("lines", "行数，默认 40", False)]),
]
for _n, _d, _ps in _EXT_TOOLS:
    TOOLS.append({"type": "function", "function": {
        "name": _n, "description": _d,
        "parameters": {"type": "object",
                       "properties": {k: {"type": "string", "description": kd} for k, kd, _ in _ps},
                       "required": [k for k, _, req in _ps if req]}}})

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
    lines.append("硬规则：① 先生教你口令「以后我说 X 就是 Y」「记住 X 等于 Y」——必须调用 alias（action teach），不能只用嘴答应；"
                 "② 数学题、算式、常识问答直接算直接答，不要调用任何工具；"
                 "③ 只说一句「随便/你定」时直接替他定一件事，别反问。")
    return "\n".join(lines)


def system_prompt(local_model=False):
    home = os.path.expanduser("~")
    _now = time.localtime()
    extra = (f"\n环境：Windows，当前用户目录 {home}，桌面 {os.path.join(home, 'Desktop')}。"
             f"\n现在的时间是 {time.strftime('%Y-%m-%d', _now)} {_WEEK[_now.tm_wday]} {time.strftime('%H:%M', _now)}"
             "（北京时间，机器本地时间，这个才是真的）。"
             "问我日期、星期、几点、今年是哪年，一律照上面这个答，不许猜也不许说自己不知道。")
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
    return SYSTEM + extra + FEWSHOT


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
$ct = [System.Windows.Automation.ControlType]
$conds = @($ct::Button, $ct::Edit, $ct::MenuItem, $ct::TabItem, $ct::CheckBox, $ct::Hyperlink, $ct::ListItem, $ct::ComboBox) | ForEach-Object { New-Object System.Windows.Automation.PropertyCondition ([System.Windows.Automation.AutomationElement]::ControlTypeProperty, $_) }
$cond = $conds[0]
for ($i = 1; $i -lt $conds.Count; $i++) { $cond = New-Object System.Windows.Automation.OrCondition ($cond, $conds[$i]) }
$found = New-Object System.Collections.ArrayList
$name = $root.Current.Name
try {
  $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
  foreach ($c in $all) {
    if ($found.Count -ge 300) { break }
    try {
      $n = $c.Current.Name
      if ($n) { [void]$found.Add($n.Trim()) }
    } catch {}
  }
} catch {}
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
$ct = [System.Windows.Automation.ControlType]
$conds = @($ct::Button, $ct::Edit, $ct::MenuItem, $ct::TabItem, $ct::CheckBox, $ct::Hyperlink, $ct::ListItem, $ct::ComboBox) | ForEach-Object { New-Object System.Windows.Automation.PropertyCondition ([System.Windows.Automation.AutomationElement]::ControlTypeProperty, $_) }
$cond = $conds[0]
for ($i = 1; $i -lt $conds.Count; $i++) { $cond = New-Object System.Windows.Automation.OrCondition ($cond, $conds[$i]) }
$script:hit = $null
try {
  $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
  foreach ($c in $all) {
    try {
      $n = $c.Current.Name
      if ($n -and $n.Contains($target)) { $script:hit = $c; break }
    } catch {}
  }
} catch {}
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
    "open": ("launch", None), "start": ("launch", None), "run": ("launch", None), "app": ("launch", None),
    "delete": ("delete_file", None), "del": ("delete_file", None), "remove": ("delete_file", None),
    "zip": ("archive", None), "unzip": ("archive", None), "compress": ("archive", None),
    "to_webp": ("batch_convert", None), "convert": ("batch_convert", None),
    "version": ("env_check", None), "versions": ("env_check", None), "env": ("env_check", None),
    "status": ("sys_status", None), "sysinfo": ("sys_status", None),
    "type": ("type_text", None), "paste": ("type_text", None), "input": ("type_text", None),
    "key": ("hotkey", None), "sendkeys": ("hotkey", None), "shortcut": ("hotkey", None),
    "win": ("window", None), "window_list": ("window", None),
    "find": ("find_files", None), "search_files": ("find_files", None),
    "clip": ("clipboard", None), "copy_text": ("clipboard", None),
    "todo": ("memo", None), "note": ("memo", None), "remind": ("memo", None),
    "git": ("git_op", None), "ping": ("net", None), "ip": ("net", None),
    "process": ("proc", None), "port": ("proc", None), "tail": ("log_tail", None),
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


# ---------------------------------------------------------------- 深度操作层（任务书补齐）

ALIAS_FILE = os.path.join(DATA, "aliases.json")
MEMO_FILE = os.path.join(DATA, "memos.json")
CLIP_FILE = os.path.join(DATA, "clipboard.json")
TRASH_DIR = os.path.join(DATA, ".trash")


def _stamp():
    return time.strftime("%Y%m%d-%H%M%S")


def _to_trash(path, why=""):
    """不真删：移到 DATA/.trash/<时间>/ 下，随时能拿回来。"""
    import shutil
    os.makedirs(TRASH_DIR, exist_ok=True)
    d = os.path.join(TRASH_DIR, _stamp())
    os.makedirs(d, exist_ok=True)
    dest = os.path.join(d, os.path.basename(str(path).rstrip("\\/")))
    shutil.move(path, dest)
    return dest


def _type_text(text):
    tf = os.path.join(DATA, "type_text.txt")
    with open(tf, "w", encoding="utf-8") as f:
        f.write(str(text))
    ps = ("Add-Type -AssemblyName System.Windows.Forms\n"
          "Set-Clipboard -Value ([System.IO.File]::ReadAllText('__F__', [System.Text.Encoding]::UTF8))\n"
          "Start-Sleep -Milliseconds 150\n"
          "[System.Windows.Forms.SendKeys]::SendWait('^v')\n"
          "Start-Sleep -Milliseconds 150\n"
          "Write-Output 'OK'\n").replace("__F__", tf.replace("'", "''"))
    out = _run_ps(ps, timeout=30)
    try:
        os.remove(tf)
    except Exception:
        pass
    if "OK" in out:
        return {"ok": True, "output": "已在当前焦点输入 %d 个字" % len(str(text))}
    return {"ok": False, "output": "输入失败：" + out[:200]}


PS_KEYS = r"""
Add-Type @"
using System; using System.Runtime.InteropServices;
public class K {
  [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
  public static void Down(byte vk){ keybd_event(vk,0,0,UIntPtr.Zero); }
  public static void Up(byte vk){ keybd_event(vk,0,2,UIntPtr.Zero); }
}
"@
$map = @{ 'ctrl'=0x11; 'control'=0x11; 'alt'=0x12; 'shift'=0x10; 'win'=0x5B; 'esc'=0x1B; 'escape'=0x1B; 'tab'=0x09; 'enter'=0x0D; 'return'=0x0D; 'space'=0x20; 'backspace'=0x08; 'delete'=0x2E; 'del'=0x2E; 'up'=0x26; 'down'=0x28; 'left'=0x25; 'right'=0x27; 'home'=0x24; 'end'=0x23; 'pgup'=0x21; 'pgdn'=0x22; 'prtsc'=0x2C; 'insert'=0x2D; '.'=0xBE; ','=0xBC; '/'=0xBF; '-'=0xBD; '='=0xBB }
for ($i=1; $i -le 12; $i++) { $map["f$i"] = 0x6F + $i }
$parts = '__KEYS__' -split '\s*\+\s*'
$vks = @()
foreach ($p in $parts) {
  $p = $p.Trim().ToLower()
  if ($p.Length -eq 0) { continue }
  if ($map.ContainsKey($p)) { $vks += [byte]$map[$p] }
  elseif ($p.Length -eq 1) { $vks += [byte][int][char]$p.ToUpper()[0] }
}
if ($vks.Count -eq 0) { Write-Output 'NOKEYS'; exit 1 }
foreach ($v in $vks) { [K]::Down($v); Start-Sleep -Milliseconds 25 }
[array]::Reverse($vks)
foreach ($v in $vks) { [K]::Up($v); Start-Sleep -Milliseconds 25 }
Write-Output ('OK|__KEYS__')
"""


def _hotkey(keys):
    k = re.sub(r"[^A-Za-z0-9]", "+", str(keys or ""))
    k = re.sub(r"\++", "+", k).strip("+")
    if not k:
        return {"ok": False, "output": "没给按键组合"}
    out = _run_ps(PS_KEYS.replace("__KEYS__", k), timeout=25)
    if "OK|" in out:
        return {"ok": True, "output": "已发送快捷键 " + k}
    if "NOKEYS" in out:
        return {"ok": False, "output": "按键组合看不懂：" + k}
    return {"ok": False, "output": "快捷键发送失败：" + out[:200]}


PS_WIN = r"""
Add-Type @"
using System; using System.Runtime.InteropServices;
public class W2 {
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
}
"@
$act = '__ACT__'; $t = '__TIT__'
if ($act -eq 'list') {
  Get-Process | Where-Object { $_.MainWindowTitle -ne '' } | ForEach-Object { "$($_.Id)|$($_.ProcessName)|$($_.MainWindowTitle)" }
  exit 0
}
$p = $null
if ($t) { $p = Get-Process | Where-Object { $_.MainWindowTitle -like "*$t*" } | Select-Object -First 1 }
if (-not $p) { Write-Output 'NOTFOUND'; exit 1 }
switch ($act) {
  'switch'   { [W2]::ShowWindow($p.MainWindowHandle, 9) | Out-Null; [W2]::SetForegroundWindow($p.MainWindowHandle) | Out-Null }
  'minimize' { [W2]::ShowWindow($p.MainWindowHandle, 6) | Out-Null }
  'maximize' { [W2]::ShowWindow($p.MainWindowHandle, 3) | Out-Null }
  'close'    { $p.CloseMainWindow() | Out-Null }
}
Write-Output ('OK|' + $p.ProcessName + '|' + $p.MainWindowTitle)
"""


def _window(action, title="", confirm=False):
    act = (action or "list").strip().lower()
    if act in ("list", "列表", "ls"):
        out = _run_ps(PS_WIN.replace("__ACT__", "list").replace("__TIT__", ""), timeout=30)
        rows = [l.strip() for l in out.splitlines() if "|" in l]
        if not rows:
            return {"ok": True, "output": "现在没有可见窗口"}
        return {"ok": True, "output": "打开的窗口（PID|进程|标题）：\n" + "\n".join(rows[:25])}
    if act in ("close", "关闭"):
        t = str(title or "").strip()
        if not t:
            return {"ok": False, "output": "要关哪个窗口？给个标题片段"}
        if not confirm:
            return _confirm("关闭窗口", t + "（未保存内容会丢，确认后关）")
        act = "close"
    scr = PS_WIN.replace("__ACT__", act.replace("'", "")).replace("__TIT__", str(title or "").replace("'", "''"))
    out = _run_ps(scr, timeout=30)
    if "NOTFOUND" in out:
        return {"ok": False, "output": "没找到标题含「%s」的窗口" % title}
    if out.startswith("OK|"):
        return {"ok": True, "output": "已%s窗口：%s" % (act, out[3:])}
    return {"ok": False, "output": "窗口操作失败：" + out[:200]}


def _find_files(name, root="", ext="", limit=30):
    base = _resolve_path(root) if str(root or "").strip() else os.path.join(os.path.expanduser("~"), "Desktop")
    if not os.path.isdir(base):
        return {"ok": False, "output": "目录不存在：" + base}
    q = str(name or "").strip().lower()
    ext = str(ext or "").strip().lower()
    if ext and not ext.startswith("."):
        ext = "." + ext
    skip = {"node_modules", ".git", "__pycache__", ".venv", "AppData"}
    hits, t0 = [], time.time()
    for r_, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in skip]
        for f in files:
            fl = f.lower()
            if q and q not in fl:
                continue
            if ext and not fl.endswith(ext):
                continue
            p = os.path.join(r_, f)
            try:
                st = os.stat(p)
            except Exception:
                continue
            hits.append((st.st_mtime, st.st_size, p))
        if time.time() - t0 > 8 or len(hits) > 2000:
            break
    if not hits:
        return {"ok": True, "output": "在 %s 下没找到名字含「%s」的文件" % (base, name)}
    hits.sort(key=lambda x: -x[0])
    rows = ["%s  (%.0fKB, %s)" % (p, sz / 1024.0, time.strftime("%m-%d %H:%M", time.localtime(m)))
            for m, sz, p in hits[:limit]]
    return {"ok": True, "output": "找到 %d 个（新的在前）：\n%s" % (len(hits), "\n".join(rows))}


def _split_list(v):
    if isinstance(v, list):
        items = v
    else:
        items = re.split(r"[\r\n;；]+|,(?=\S)", str(v or ""))
    return [str(x).strip().strip('"') for x in items if str(x).strip().strip('"')]


def _file_op(action, source, target, confirm=False):
    import shutil
    act = (action or "").strip().lower()
    raw_tgt = str(target or "").strip().strip('"')
    srcs = [_resolve_path(x) for x in _split_list(source)]
    tgt = _resolve_path(raw_tgt) if raw_tgt else ""
    if act == "mkdir":
        if not tgt:
            return {"ok": False, "output": "要建哪个目录？"}
        if os.path.isdir(tgt):
            return {"ok": True, "output": "目录已存在：" + tgt}
        os.makedirs(tgt, exist_ok=True)
        return {"ok": True, "output": "已建目录 " + tgt}
    if act not in ("copy", "move", "rename"):
        return {"ok": False, "output": "file_op 只支持 mkdir / copy / move / rename"}
    missing = [s for s in srcs if not os.path.exists(s)]
    if missing:
        return {"ok": False, "output": "源不存在：" + missing[0]}
    plan = []
    if act == "rename":
        if len(srcs) != 1 or not tgt:
            return {"ok": False, "output": "rename 一次改一个：source 给原路径，target 给新名字或新路径"}
        # target 可能只是新名字（b2.txt）：相对名就落在源文件同目录
        if os.path.isabs(raw_tgt) or "/" in raw_tgt or "\\" in raw_tgt:
            dst = tgt
        else:
            dst = os.path.join(os.path.dirname(srcs[0]), raw_tgt)
        plan = [(srcs[0], dst)]
    else:
        if len(srcs) > 1:
            if not os.path.isdir(tgt):
                return {"ok": False, "output": "多个文件时 target 要给一个存在的目录"}
            plan = [(s, os.path.join(tgt, os.path.basename(s))) for s in srcs]
        else:
            dst = tgt
            if os.path.isdir(tgt):
                dst = os.path.join(tgt, os.path.basename(srcs[0]))
            plan = [(srcs[0], dst)]
    exists = [d for _, d in plan if os.path.exists(d)]
    need_confirm = bool(exists) or len(plan) > 1
    preview = "\n".join("%s → %s" % (os.path.basename(a), b) for a, b in plan[:30])
    if need_confirm and not confirm:
        why = ("要覆盖 " + str(len(exists)) + " 个已存在文件；" if exists else "") + ("批量 %d 个；" % len(plan) if len(plan) > 1 else "")
        return _confirm("%s 预览（%s）" % (act, why.strip("；")), "\n" + preview + "\n确认后执行")
    done = []
    try:
        for a, d in plan:
            if os.path.exists(d):
                _to_trash(d)
            os.makedirs(os.path.dirname(os.path.abspath(d)), exist_ok=True)
            if act == "copy":
                if os.path.isdir(a):
                    shutil.copytree(a, d)
                else:
                    shutil.copy2(a, d)
            else:
                shutil.move(a, d)
            done.append((a, d))
    except Exception as e:
        for a, d in reversed(done):          # 失败回退：把已经动过的搬回去
            try:
                if os.path.exists(d):
                    _to_trash(d)
                shutil.move(a, a) if os.path.exists(a) else shutil.move(d, a)
            except Exception:
                pass
        return {"ok": False, "output": "失败已回退（%s）：%s" % (type(e).__name__, e)}
    return {"ok": True, "output": "已%s %d 项：\n%s" % (act, len(done), "\n".join("%s → %s" % (os.path.basename(a), d) for a, d in done[:30]))}


def _delete_file(path, confirm=False):
    p = _resolve_path(path)
    if not os.path.exists(p):
        return {"ok": False, "output": "不存在：" + p}
    if not confirm:
        size = os.path.getsize(p) if os.path.isfile(p) else 0
        kind = "文件夹" if os.path.isdir(p) else "文件"
        return _confirm("删除%s" % kind, "%s（%dB，移到回收目录可恢复）" % (p, size))
    try:
        dest = _to_trash(p)
    except Exception as e:
        return {"ok": False, "output": "删除失败：%s" % e}
    return {"ok": True, "output": "已删除 %s（移到了回收目录 %s，可恢复）" % (p, dest)}


def _bsdtar():
    import shutil
    t = shutil.which("tar")
    if t:
        return t
    for c in (r"C:\Windows\System32\tar.exe",
              os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "..", "tools", "tar.exe")):
        if os.path.exists(c):
            return c
    return None


def _archive(action, path, target=""):
    """压缩包。zip 走 Python 标准库 zipfile（bsdtar 遇到 C: 盘符会当成远程主机）；
    rar/7z 这类用 bsdtar，并在压缩包所在目录里用相对名调用，避开盘符问题。"""
    import zipfile
    p = _resolve_path(path)
    act = (action or "").strip().lower()
    is_zip = p.lower().endswith(".zip")

    if act == "create":
        src = _resolve_path(target) if str(target or "").strip() else None
        if not src or not os.path.exists(src):
            return {"ok": False, "output": "要打包的文件夹不存在：" + str(target)}
        if not is_zip:
            p = p + ".zip"
        base = os.path.dirname(src.rstrip("\\/"))
        n = 0
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            if os.path.isdir(src):
                for r_, dirs, files in os.walk(src):
                    for f in files:
                        fp = os.path.join(r_, f)
                        z.write(fp, os.path.relpath(fp, base))
                        n += 1
            else:
                z.write(src, os.path.basename(src))
                n = 1
        return {"ok": True, "output": "已打包 %d 个文件：%s（%.1f KB）" % (n, p, os.path.getsize(p) / 1024.0)}

    if not os.path.exists(p):
        return {"ok": False, "output": "压缩包不存在：" + p}

    def _names():
        if is_zip:
            with zipfile.ZipFile(p) as z:
                return z.namelist()
        t = _bsdtar()
        if not t:
            return []
        r = subprocess.run([t, "-tf", os.path.basename(p)], cwd=os.path.dirname(p) or ".", capture_output=True, timeout=30)
        return _decode(r.stdout).splitlines()

    if act == "list":
        names = _names()
        return {"ok": bool(names), "output": "里面有 %d 项：\n%s" % (len(names), "\n".join(names[:60]))}

    if act == "extract":
        names = _names()
        dst = _resolve_path(target) if str(target or "").strip() else os.path.join(os.path.dirname(p), os.path.splitext(os.path.basename(p))[0])
        os.makedirs(dst, exist_ok=True)
        listing = "\n".join(names[:20]) + ("\n…" if len(names) > 20 else "")
        if is_zip:
            with zipfile.ZipFile(p) as z:
                z.extractall(dst)
            return {"ok": True, "output": "已解压 %d 项到 %s：\n%s" % (len(names), dst, listing)}
        t = _bsdtar()
        if not t:
            return {"ok": False, "output": "这个格式需要 bsdtar，本机没有"}
        r = subprocess.run([t, "-xf", os.path.basename(p), "-C", os.path.abspath(dst)], cwd=os.path.dirname(p) or ".",
                           capture_output=True, timeout=300)
        if r.returncode != 0:
            return {"ok": False, "output": "解压失败：" + _decode(r.stderr)[:300]}
        return {"ok": True, "output": "已解压 %d 项到 %s：\n%s" % (len(names), dst, listing)}

    return {"ok": False, "output": "archive 只支持 list / extract / create"}


def _clipboard(action, text=""):
    act = (action or "get").strip().lower()
    hist = load_json(CLIP_FILE, [])
    if act == "get":
        out = _run_ps("Get-Clipboard -Raw", timeout=15)
        return {"ok": True, "output": out[:2000] or "（剪贴板是空的）"}
    if act == "set":
        if not text:
            return {"ok": False, "output": "没给要写入的文字"}
        tf = os.path.join(DATA, "clip.txt")
        with open(tf, "w", encoding="utf-8") as f:
            f.write(str(text))
        out = _run_ps("Set-Clipboard -Value ([System.IO.File]::ReadAllText('__F__', [System.Text.Encoding]::UTF8)); 'OK'".replace("__F__", tf.replace("'", "''")), timeout=15)
        try:
            os.remove(tf)
        except Exception:
            pass
        hist = ([{"text": str(text)[:500], "at": _stamp()}] + [h for h in hist if h.get("text") != str(text)[:500]])[:20]
        save_json(CLIP_FILE, hist)
        return {"ok": "OK" in out, "output": "已写入剪贴板（%d 字）" % len(str(text))}
    if act == "history":
        if not hist:
            return {"ok": True, "output": "还没有剪贴板历史"}
        return {"ok": True, "output": "最近 %d 条：\n%s" % (len(hist), "\n".join("%s  %s" % (h.get("at"), h.get("text")) for h in hist))}
    return {"ok": False, "output": "clipboard 只支持 get / set / history"}


def _sys_status():
    ps = r"""
$os = Get-CimInstance Win32_OperatingSystem
$tot = [math]::Round($os.TotalVisibleMemorySize/1MB,1); $free = [math]::Round($os.FreePhysicalMemory/1MB,1)
$cpu = (Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average
"MEM|$tot|$free|$([math]::Round(($tot-$free)/$tot*100,0))"
"CPU|$cpu"
Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" | ForEach-Object { "DISK|$($_.DeviceID)|$([math]::Round($_.Size/1GB,0))|$([math]::Round($_.FreeSpace/1GB,1))" }
Get-Process | Sort-Object WS -Descending | Select-Object -First 5 | ForEach-Object { "TOP|$($_.ProcessName)|$([math]::Round($_.WS/1MB,0))" }
"""
    out = _run_ps(ps, timeout=60)
    lines = ["当前时间：%s %s %s" % (time.strftime("%Y-%m-%d"), _WEEK[time.localtime().tm_wday],
                                  time.strftime("%H:%M"))]
    for l in out.splitlines():
        p = l.strip().split("|")
        if p[0] == "MEM":
            lines.append("内存：共 %s GB，可用 %s GB，已用 %s%%" % (p[1], p[2], p[3]))
        elif p[0] == "CPU":
            lines.append("CPU 占用：%s%%" % p[1])
        elif p[0] == "DISK":
            lines.append("磁盘 %s：%s GB，剩 %s GB" % (p[1], p[2], p[3]))
        elif p[0] == "TOP":
            lines.append("占内存：%s %s MB" % (p[1], p[2]))
    return {"ok": bool(lines), "output": "\n".join(lines) or ("取不到系统状态：" + out[:200])}


def _proc(action, value, confirm=False):
    act = (action or "").strip().lower()
    v = str(value or "").strip()
    if not v:
        return {"ok": False, "output": "要查/查哪个进程或端口？"}
    if act in ("list", "find", "找"):
        ps = "Get-Process | Where-Object { $_.ProcessName -like '*__V__*' } | Sort-Object WS -Descending | Select-Object -First 15 | ForEach-Object { \"$($_.Id)|$($_.ProcessName)|$([math]::Round($_.WS/1MB,0))\" }"
        out = _run_ps(ps.replace("__V__", v.replace("'", "''")), timeout=40)
        rows = [l.strip() for l in out.splitlines() if "|" in l]
        if not rows:
            return {"ok": True, "output": "没有名字含「%s」的进程" % v}
        return {"ok": True, "output": "进程（PID|名字|内存MB）：\n" + "\n".join(rows)}
    if act in ("port", "端口"):
        r = subprocess.run(["netstat", "-ano"], capture_output=True, timeout=30)
        out = _decode(r.stdout)
        hits = [l.strip() for l in out.splitlines() if (":" + v) in l and "LISTENING" in l]
        if not hits:
            return {"ok": True, "output": "端口 %s 没有程序在监听" % v}
        pids = sorted({l.split()[-1] for l in hits if l.split()})
        names = []
        for pid in pids:
            ps = "Get-Process -Id __P__ -ErrorAction SilentlyContinue | ForEach-Object { $_.ProcessName }"
            nm = _run_ps(ps.replace("__P__", pid), timeout=20).strip()
            names.append("%s (PID %s)" % (nm or "?", pid))
        return {"ok": True, "output": "端口 %s 被占用：%s\n%s" % (v, "、".join(names), "\n".join(hits[:5]))}
    if act in ("kill", "杀", "结束"):
        if not confirm:
            ps = "Get-Process | Where-Object { $_.Id -eq __V__ -or $_.ProcessName -like '*__N__*' } | Select-Object -First 5 | ForEach-Object { \"$($_.Id)|$($_.ProcessName)\" }"
            out = _run_ps(ps.replace("__V__", v if v.isdigit() else "0").replace("__N__", v if not v.isdigit() else "___none___"), timeout=30)
            return _confirm("结束进程", (out.strip() or v) + " —— 没保存的内容会丢")
        r = subprocess.run(["taskkill", "/PID", v, "/F"] if v.isdigit() else ["taskkill", "/IM", v if v.lower().endswith(".exe") else v + ".exe", "/F"],
                           capture_output=True, timeout=20)
        return {"ok": r.returncode == 0, "output": _decode(r.stdout + r.stderr)[:300]}
    return {"ok": False, "output": "proc 只支持 list / port / kill"}


_APP_MAP = {
    "记事本": "notepad", "notepad": "notepad", "计算器": "calc", "calc": "calc", "画图": "mspaint",
    "命令提示符": "cmd", "cmd": "cmd", "终端": "wt", "资源管理器": "explorer", "文件管理器": "explorer",
    "任务管理器": "taskmgr", "控制面板": "control", "设置": "ms-settings:",
    "edge": "msedge", "chrome": "chrome", "浏览器": None,
    "微信": "wechat", "wechat": "wechat", "qq": "qq", "钉钉": "dingtalk", "飞书": "feishu",
    "vscode": "code", "code": "code", "邮件": "outlook", "记事": "notepad",
}


def _find_lnk(name):
    """在桌面 + 开始菜单（用户/公共）里按名字找快捷方式。"""
    home = os.path.expanduser("~")
    roots = [os.path.join(home, "Desktop"),
             os.path.join(home, "AppData", "Roaming", "Microsoft", "Windows", "Start Menu", "Programs"),
             os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "Microsoft", "Windows", "Start Menu", "Programs")]
    q = str(name or "").strip().lower()
    best = None
    for root in roots:
        if not os.path.isdir(root):
            continue
        for r_, dirs, files in os.walk(root):
            for f in files:
                if not f.lower().endswith((".lnk", ".url", ".exe")):
                    continue
                stem = os.path.splitext(f)[0].lower()
                if q and (q == stem or q in stem or stem in q):
                    p = os.path.join(r_, f)
                    score = 0 if q == stem else 1 + abs(len(stem) - len(q))
                    if best is None or score < best[0]:
                        best = (score, p)
    return best[1] if best else None


def _launch(name):
    raw = str(name or "").strip().strip('"')
    if not raw:
        return {"ok": False, "output": "要打开什么？"}
    low = raw.lower()
    # 1) URL
    if re.match(r"^https?://", low):
        os.startfile(raw)
        return {"ok": True, "output": "已打开网址 " + raw}
    # 2) 桌面/文档/下载 等别名目录
    home = os.path.expanduser("~")
    for alias, real in _HOME_ALIASES.items():
        if low in (alias, real.lower()):
            d = os.path.join(home, real)
            if os.path.isdir(d):
                os.startfile(d)
                return {"ok": True, "output": "已打开文件夹 " + d}
    # 3) 直接是存在的路径
    cand = _resolve_path(raw)
    if os.path.exists(cand):
        os.startfile(cand)
        return {"ok": True, "output": "已打开 " + cand}
    # 4) 内置映射 / PATH
    exe = _APP_MAP.get(raw) or _APP_MAP.get(low)
    if exe is None and (raw in ("浏览器", "browser", "default")):
        os.startfile("https://www.bing.com")
        return {"ok": True, "output": "已打开默认浏览器"}
    if exe:
        try:
            subprocess.Popen(["cmd", "/c", "start", "", exe], shell=False, creationflags=0x08000000)
            return {"ok": True, "output": "已打开 " + raw}
        except Exception as e:
            return {"ok": False, "output": "打不开 %s：%s" % (raw, e)}
    # 5) 快捷方式
    lnk = _find_lnk(raw)
    if lnk:
        os.startfile(lnk)
        return {"ok": True, "output": "已打开 " + os.path.basename(lnk)}
    # 6) 交给 start 试一次（注册表 App Paths 里的程序）
    r = subprocess.run(["cmd", "/c", "start", "", raw], capture_output=True, timeout=15)
    if r.returncode == 0:
        return {"ok": True, "output": "已尝试打开 " + raw}
    return {"ok": False, "output": "没找到叫「%s」的程序/文件/网址" % raw}


def _alias(action, phrase="", command=""):
    acts = load_json(ALIAS_FILE, {})
    act = (action or "").strip().lower()
    if act in ("list", "列表", "all"):
        if not acts:
            return {"ok": True, "output": "还没有别名。说「以后我说开工就是打开记事本」就能教一个。"}
        return {"ok": True, "output": "别名（%d 个）：\n%s" % (len(acts), "\n".join("%s = %s" % (k, v) for k, v in acts.items()))}
    if act in ("teach", "add", "教", "记住"):
        ph, cmd = str(phrase or "").strip(), str(command or "").strip()
        if not ph or not cmd:
            return {"ok": False, "output": "别名教学要说清：以后我说「开工」就是「打开记事本」"}
        acts[ph] = cmd
        save_json(ALIAS_FILE, acts)
        return {"ok": True, "output": "记住了：%s = %s" % (ph, cmd)}
    if act in ("forget", "del", "remove", "忘记"):
        ph = str(phrase or "").strip()
        if ph in acts:
            acts.pop(ph)
            save_json(ALIAS_FILE, acts)
            return {"ok": True, "output": "忘了别名「%s」" % ph}
        return {"ok": True, "output": "没有叫「%s」的别名" % ph}
    return {"ok": False, "output": "alias 只支持 teach / forget / list"}


def _memo(action, text=""):
    items = load_json(MEMO_FILE, [])
    act = (action or "list").strip().lower()
    if act in ("add", "记", "加"):
        if not text:
            return {"ok": False, "output": "记什么？"}
        items.append({"text": str(text), "done": False, "at": time.strftime("%m-%d %H:%M")})
        save_json(MEMO_FILE, items)
        return {"ok": True, "output": "记下了（第 %d 条）：%s" % (len(items), text)}
    if act in ("list", "列出", "ls"):
        if not items:
            return {"ok": True, "output": "没有待办"}
        return {"ok": True, "output": "\n".join("%d. [%s] %s  %s" % (i + 1, "x" if m["done"] else " ", m["text"], m["at"])
                                                 for i, m in enumerate(items))}
    if act in ("done", "完成", "划掉"):
        t = str(text or "").strip()
        hit = None
        if t.isdigit() and 1 <= int(t) <= len(items):
            hit = items[int(t) - 1]
        else:
            for m in items:
                if t and t in m["text"]:
                    hit = m
                    break
        if not hit:
            return {"ok": False, "output": "没找到这条待办：" + t}
        hit["done"] = True
        save_json(MEMO_FILE, items)
        return {"ok": True, "output": "已划掉：" + hit["text"]}
    return {"ok": False, "output": "memo 只支持 add / list / done"}


def _git_op(action, repo="", message="", confirm=False):
    act = (action or "status").strip().lower()
    d = _resolve_path(repo) if str(repo or "").strip() else os.path.expanduser("~")
    if not os.path.isdir(os.path.join(d, ".git")):
        return {"ok": False, "output": "%s 不是 git 仓库" % d}
    def g(*a):
        r = subprocess.run(["git", *a], cwd=d, capture_output=True, timeout=60)
        return r.returncode, _decode(r.stdout + r.stderr)
    if act == "status":
        _, o = g("status", "--short", "-b")
        return {"ok": True, "output": o[:2000] or "(干净)"}
    if act == "diff":
        _, o = g("diff", "--stat")
        return {"ok": True, "output": o[:2000] or "(没有未提交改动)"}
    if act == "log":
        _, o = g("log", "--oneline", "-10")
        return {"ok": True, "output": o[:1500]}
    if act == "commit":
        _, st = g("status", "--short")
        if not st.strip():
            return {"ok": True, "output": "没有要提交的改动"}
        msg = str(message or "").strip() or "update"
        if not confirm:
            return _confirm("git commit", msg + "\n" + st[:800])
        g("add", "-A")
        rc, o = g("commit", "-m", msg)
        return {"ok": rc == 0, "output": o[:500]}
    if act == "push":
        rc, o = g("push")
        return {"ok": rc == 0, "output": o[:500]}
    return {"ok": False, "output": "git_op 只支持 status / diff / log / commit / push"}


def _local_ipv4s():
    ips = []
    try:
        r = subprocess.run(["ipconfig"], capture_output=True, timeout=15)
        out = _decode(r.stdout)
        for m in re.findall(r"IPv4[^:：]*[:：]\s*([0-9.]+)", out):
            if not m.startswith("127.") and m not in ips:
                ips.append(m)
    except Exception:
        pass
    if not ips:
        try:
            import socket
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ips.append(s.getsockname()[0])
            s.close()
        except Exception:
            pass
    return ips


def _net(action, target=""):
    act = (action or "ip").strip().lower()
    if act == "ip":
        ips = _local_ipv4s()
        return {"ok": bool(ips), "output": "本机地址：" + "、".join(ips) if ips else "查不到本机地址"}
    if act == "ping":
        t = str(target or "").strip()
        if not t:
            return {"ok": False, "output": "ping 谁？"}
        r = subprocess.run(["ping", "-n", "2", "-w", "1500", t], capture_output=True, timeout=20)
        out = _decode(r.stdout)
        tail = [l.strip() for l in out.splitlines() if l.strip()][-3:]
        return {"ok": r.returncode == 0, "output": "ping %s：%s\n%s" % (t, "通" if r.returncode == 0 else "不通", "\n".join(tail))}
    if act == "lan":
        def _rank(ip):
            if ip.startswith("192.168."):
                return 0
            if ip.startswith("10."):
                return 1
            return 2
        ips = sorted([i for i in _local_ipv4s() if i.startswith(("192.168.", "10.", "172."))], key=_rank)
        if not ips:
            return {"ok": False, "output": "本机没有局域网地址（只有代理/虚拟网卡）"}
        net = ".".join(ips[0].split(".")[:3]) + "."
        r = subprocess.run(["arp", "-a"], capture_output=True, timeout=20)
        out = _decode(r.stdout)
        hits = []
        for l in out.splitlines():
            m = re.match(r"\s*(" + re.escape(net) + r"\d+)\s+([0-9a-fA-F-]{17})\s+(\S+)", l)
            if m:
                hits.append("%s  %s  %s" % (m.group(1), m.group(2), m.group(3)))
        return {"ok": True, "output": "同网段 %s0/24 已知设备 %d 台：\n%s" % (net, len(hits), "\n".join(hits) or "（arp 表里还没有）")}
    return {"ok": False, "output": "net 只支持 ip / ping / lan"}


def _env_check():
    out = []
    for exe in ("python", "node", "git"):
        try:
            v = subprocess.run([exe, "--version"], capture_output=True, timeout=15)
            ver = _decode(v.stdout + v.stderr).strip().splitlines()[0]
        except Exception as e:
            ver = "未安装（%s）" % e
        w = subprocess.run(["cmd", "/c", "where", exe], capture_output=True, timeout=15)
        where = _decode(w.stdout).strip().splitlines()
        out.append("%s: %s\n    %s" % (exe, ver, where[0] if where else "找不到路径"))
    return {"ok": True, "output": "\n".join(out)}


def _batch_convert(source, ext="", confirm=False):
    try:
        from PIL import Image
    except Exception as e:
        return {"ok": False, "output": "本机 Python 没装 Pillow，转不了图：%s" % e}
    d = _resolve_path(source) if str(source or "").strip() else os.path.join(os.path.expanduser("~"), "Desktop")
    if not os.path.isdir(d):
        return {"ok": False, "output": "目录不存在：" + d}
    exts = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp")
    e = str(ext or "").strip().lower()
    files = []
    for f in sorted(os.listdir(d)):
        p = os.path.join(d, f)
        if not os.path.isfile(p):
            continue
        if os.path.splitext(f)[1].lower() not in exts:
            continue
        if e and os.path.splitext(f)[1].lower() != (e if e.startswith(".") else "." + e):
            continue
        if os.path.splitext(f)[1].lower() == ".webp":
            continue
        files.append(p)
    if not files:
        return {"ok": True, "output": "在 %s 下没有能转的图片" % d}
    plan = "\n".join("%s → %s.webp" % (os.path.basename(p), os.path.splitext(os.path.basename(p))[0]) for p in files[:40])
    if not confirm:
        return _confirm("批量转 webp（%d 张）" % len(files), "\n" + plan + "\n确认后开始转换")
    ok = 0
    bad = []
    for p in files:
        dst = os.path.splitext(p)[0] + ".webp"
        try:
            with Image.open(p) as im:
                im.save(dst, "WEBP", quality=85)
            ok += 1
        except Exception as ex:
            bad.append("%s: %s" % (os.path.basename(p), ex))
    return {"ok": True, "output": "转了 %d/%d 张为 webp（在 %s）%s" % (ok, len(files), d, ("，失败 " + "；".join(bad[:5])) if bad else "")}


def _log_tail(path, lines="40"):
    p = _resolve_path(path)
    if not os.path.isfile(p):
        return {"ok": False, "output": "文件不存在：" + p}
    try:
        n = int(str(lines or 40))
    except Exception:
        n = 40
    with open(p, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - 200000))
        data = f.read()
    rows = _decode(data).splitlines()
    return {"ok": True, "output": "最后 %d 行（%s）：\n%s" % (min(n, len(rows)), os.path.basename(p), "\n".join(rows[-n:]))}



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

        if name == "type_text":
            return _type_text(args.get("text", ""))
        if name == "hotkey":
            return _hotkey(args.get("keys", ""))
        if name == "window":
            return _window(args.get("action", "list"), args.get("title", ""), confirm)
        if name == "find_files":
            return _find_files(args.get("name", ""), args.get("root", ""), args.get("ext", ""))
        if name == "file_op":
            return _file_op(args.get("action", ""), args.get("source", ""), args.get("target", ""), confirm)
        if name == "delete_file":
            return _delete_file(args.get("path", ""), confirm)
        if name == "archive":
            return _archive(args.get("action", ""), args.get("path", ""), args.get("target", ""))
        if name == "clipboard":
            return _clipboard(args.get("action", "get"), args.get("text", ""))
        if name == "sys_status":
            return _sys_status()
        if name == "proc":
            return _proc(args.get("action", ""), args.get("value", ""), confirm)
        if name == "launch":
            return _launch(args.get("name", ""))
        if name == "alias":
            return _alias(args.get("action", ""), args.get("phrase", ""), args.get("command", ""))
        if name == "memo":
            return _memo(args.get("action", ""), args.get("text", ""))
        if name == "git_op":
            return _git_op(args.get("action", ""), args.get("repo", ""), args.get("message", ""), confirm)
        if name == "net":
            return _net(args.get("action", "ip"), args.get("target", ""))
        if name == "env_check":
            return _env_check()
        if name == "batch_convert":
            return _batch_convert(args.get("source", ""), args.get("ext", ""), confirm)
        if name == "log_tail":
            return _log_tail(args.get("path", ""), args.get("lines", "40"))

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
                # 只留最近 20 张：另存一份到 shots/ 并清理旧的
                try:
                    import shutil
                    sd = os.path.join(DATA, "shots")
                    os.makedirs(sd, exist_ok=True)
                    copy_to = os.path.join(sd, "shot-%s.jpg" % _stamp())
                    shutil.copy2(SCREEN, copy_to)
                    shots = sorted(f for f in os.listdir(sd) if f.startswith("shot-"))
                    for f in shots[:-20]:
                        os.remove(os.path.join(sd, f))
                except Exception:
                    copy_to = SCREEN
                return {"ok": True, "output": "截图已保存: " + copy_to + (f" ({out})" if out and "%" not in out else "")}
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
                    # 长段落文字（聊天正文等）不是按钮，丢掉；同名去重、最多 60 个
                    if v and len(v) <= 30 and v not in items and len(items) < 60:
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


def _ollama_msgs(messages):
    """发给 Ollama 前把 assistant tool_calls 的 arguments 从 JSON 字符串还原成对象。
    Ollama 只认对象；字符串会 400「Value looks like object, but can't find closing '}'」。"""
    out = []
    for m in messages:
        tcs = m.get("tool_calls")
        if not tcs:
            out.append(m)
            continue
        m2 = dict(m)
        fixed = []
        for tc in tcs:
            fn = dict(tc.get("function") or {})
            a = fn.get("arguments")
            if isinstance(a, str):
                try:
                    fn["arguments"] = json.loads(a) if a.strip() else {}
                except Exception:
                    fn["arguments"] = {}
            fixed.append({**tc, "function": fn})
        m2["tool_calls"] = fixed
        out.append(m2)
    return out


def _ollama_chat(cfg, messages, tools, on_delta=None):
    """原生 Ollama /api/chat，think=False。on_delta 不为 None 时走流式。"""
    url = _ollama_url(cfg["base"], "/api/chat")
    stream = on_delta is not None
    payload = {"model": cfg["model"], "messages": _ollama_msgs(messages), "stream": bool(stream), "think": False,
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


# ------- 闲聊里「编具体东西」的兜底：4B 拗不过自己的想象力，命中就让它重说一次 ---------
_THINGS_RE = re.compile(
    r"咖啡|茶|冰箱|微波炉|黄瓜|西瓜|木耳|西兰花|汤|菜谱|外卖|窗帘|台灯|沙发|靠枕|阳台|外套|"
    r"被子|枕头|花盆|绿萝|鱼缸|猫|狗|它说|仿佛|宛如|像.{0,4}一样")
_CHATTY_RE = re.compile(r"随便|你定|都行|不知道|你说呢|看你的|听你的|无聊|在吗|累了|好累|有点累|烦|"
                        r"谢谢|辛苦|早上好|早安|晚安|不困|睡不着|吃什么|笑话|夸|没用|好笨|这么慢|"
                        r"爱不爱|爱我|在不在|陪我|休息|歇|周末|天气")




# 4B 复述能力有限：讲笑话时容易把自己编的「猫数星星 / 冰箱剩芝士」当笑话。
# 重说一次还编，就从这儿拿一条干净的（都是普通笑话，不含具体物件/数字）。
JOKE_BANK = [
    "有个人说他从不迟到，每次都是第二天到。",
    "有个人说他记性好，我问他借了多少钱，他说忘了。",
    "同事问我周末干嘛，我说等周一。",
    "有个人说他怕黑，然后他关了灯说这样就好了。",
    "老师问这题难不难，全班都说难，老师说他也没看懂。",
    "有个人说要减肥，然后他减了早餐。",
    "我朋友说要早起，第二天他确实起了，然后又睡了。",
    "有个人说他很会聊天，然后全程都是我在说。",
    "有个人说他从不熬夜，我说那是你没看时间。",
    "我朋友说他手机省电，因为它一直是关机的。",
]


def _joke_reply():
    import random
    return "先生，讲一个：" + random.choice(JOKE_BANK)

def _invents_things(user, reply):
    """闲聊时凭空编出具体物品/食物/家电 → 判为不可信，触发重说。带工具调用的不动。"""
    r = (reply or "").strip()
    u = (user or "").strip()
    if not r or "<tool_call" in r or len(r) > 120:
        return False
    if not _CHATTY_RE.search(u):
        return False          # 不是闲聊（可能在办正事，提到文件名/内容不算编）
    if re.search(r"C:\\\\|/[A-Za-z]|\.(txt|md|json|py|exe|png|log|xlsx|csv)", r):
        return False          # 真在说文件，不拦
    return bool(_THINGS_RE.search(r))


_MULTI_RE = re.compile(r"(然后|再|接着|顺便|最后|并且|有就|就).{0,14}"
                       r"(存|写|放|加|记|转|删|关|结束|杀|复制|拷|建|压|解|提交|保存|发|打|按|点|截)"
                       r"|存到|存进|写进|放进|加到|记进|转成|转为|放到|记到|拷到|复制到")
_ACTION_VERB = re.compile(r"存|写|放|加|记|转|删|关|结束|杀|复制|拷|建|压|解|提交|保存")


def _next_step_hint(user, executed, last_out):
    """模型只用嘴说了结时，给它一句「下一步调哪个工具」的明确提示（4B 说清楚才会真调）。"""
    u = (user or "")
    out = (last_out or "").strip().replace("\n", " ")[:60]
    if re.search(r"待办|记个事|记一下|记进|加到待办|加到清单|记下", u):
        return "还剩一步：把内容记进待办。请调用 memo（action=add，text=%s）。" % (out or "上一步读到的内容")
    m = re.search(r"(?:存到|存进|存成|写进|写到|放到|放进)\s*(?:桌面|Desktop)[/\\]?的?\s*([^\s，。,]+)", u)
    if m or re.search(r"存到|存进|存成|写进|写到|保存到", u):
        name = m.group(1) if m else "文件.txt"
        if not re.search(r"\.\w+$", name):
            name += ".txt"
        return "还剩一步：把内容写进文件。请调用 write_file（path=Desktop/%s，content=%s）。" % (name, out or "上一步的内容")
    if re.search(r"删|清掉|清理", u):
        return "还剩一步：删掉那个文件。请调用 delete_file（path=上一步提到的路径）。"
    if re.search(r"webp|转格式|转成", u, re.I):
        return "还剩一步：批量转换。请调用 batch_convert。"
    if re.search(r"提交|commit", u):
        return "还剩一步：提交改动。请调用 git_op（action=commit，message=update）。"
    if re.search(r"结束|杀掉|关掉那个进程|终止", u):
        return "还剩一步：结束那个进程。请调用 proc（action=kill，value=上一步的 PID）。"
    if re.search(r"关掉|关闭", u) and re.search(r"窗口|记事本|浏览器", u):
        return "还剩一步：关闭窗口。请调用 window（action=close，title=上一步的窗口名）。"
    if re.search(r"拷|复制到|复制进", u):
        return "还剩一步：复制文件。请调用 file_op（action=copy，source=上一步的文件，target=目标目录）。"
    if re.search(r"打成|压缩|zip", u, re.I):
        return "还剩一步：打包。请调用 archive（action=create，path=Desktop/打包.zip，target=上一步的目录）。"
    if re.search(r"解压", u):
        return "还剩一步：解压。请调用 archive（action=extract，path=上一步的压缩包，target=Desktop/解压）。"
    if re.search(r"点(一下)?[「\"]?[\u4e00-\u9fa5]{2,6}[」\"]?|点击", u):
        m2 = re.search(r"点(?:一下)?[「\"]?([\u4e00-\u9fa5]{2,6})[」\"]?", u)
        return "还剩一步：点击控件。请调用 click_text（text=%s）。" % (m2.group(1) if m2 else "按钮名")
    if re.search(r"ctrl\+|alt\+|按一下|按 ", u, re.I):
        m3 = re.search(r"((?:ctrl|alt|shift|win)\+[a-z]+)", u, re.I)
        return "还剩一步：发快捷键。请调用 hotkey（keys=%s）。" % (m3.group(1) if m3 else "ctrl+s")
    if re.search(r"列一下|看一下|看看|查一下", u):
        return None
    return "还没做完，请继续调用工具。"


def _claims_done_without_tool(user, reply, executed):
    """先生一句话里要办两件事（第二件是明确的操作动词），模型只调了一个工具就开口说了结。
    这时不管它用词是「已经放进」还是「直接加进就是了」，都让它把第二步真正调出来。"""
    r = (reply or "").strip()
    u = (user or "").strip()
    if not r or "<tool_call" in r or len(r) > 200:
        return False
    if len(executed) >= 2:
        return False        # 已经调过两个工具，那是在总结
    if not _MULTI_RE.search(u):
        return False
    # 排除「…再告诉我/再说/再列一下」这类只是要一句话说明的
    tail = u[u.rfind("再"):] if "再" in u else u
    if not _ACTION_VERB.search(u):
        return False
    return True


def _strip_speaker_prefix(text):
    """模型偶尔照 few-shot 的格式把「贾维斯：」当正文前缀输出，去掉它。"""
    t = (text or "").strip()
    m = re.match(r"^(贾维斯|Jarvis)\s*[：:]\s*", t)
    if m and len(t) > m.end():
        return t[m.end():].lstrip()
    return t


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
    # 同一句在末尾又抄一遍（可能是整句带标点的重复，长度略有出入）
    m = len(t)
    for cut in range(m // 3, m - 8):
        tail = t[cut:].strip()
        head = t[:cut].strip()
        if len(tail) >= 10 and len(head) >= 10 and difflib.SequenceMatcher(None, head[-len(tail):], tail).ratio() > 0.82:
            return t[:cut].strip().rstrip("。；;，,")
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
        if "<tool_call" in msg["content"]:
            msg["content"] = msg["content"].split("<tool_call", 1)[0].strip()
    if msg.get("content"):
        if _looks_like_deliberation(msg["content"]):
            msg["_delib"] = True
        msg["content"] = _collapse_repeat(_strip_deliberation(_strip_speaker_prefix(msg["content"])))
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


_WEEK = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def _desk_name(p):
    """给删除/启动用：只写文件名的，落到桌面。"""
    p = str(p or "").strip().strip('"')
    if not p:
        return ""
    cand = _resolve_path(p)
    if os.path.exists(cand):
        return cand
    d = os.path.join(os.path.expanduser("~"), "Desktop", os.path.basename(p))
    return d if os.path.exists(d) else cand


def _fast_intent(text):
    """本地秒答层：别名、时间日期、打开程序、系统状态 —— 不走大模型。

    返回 ("reply", 文本) / ("tool", 工具名, 参数) / None（交给模型）。
    """
    t = str(text or "").strip()
    if not t or len(t) > 40:
        return None
    aliases = load_json(ALIAS_FILE, {})
    # 教别名：以后我说开工就是打开记事本 / 开工=打开记事本
    m = re.match(r"^(?:以后|以后我|今后)?(?:我)?(?:说|喊)?\s*[「\"'（(]?([^「」\"'（）()=＝→，,]{1,10})[」\"'）)]?\s*(?:就是|＝|=|→|代表)\s*(.+?)[。.!！]?$", t)
    if m:
        return ("tool", "alias", {"action": "teach", "phrase": m.group(1).strip(), "command": m.group(2).strip()})
    if re.match(r"^(别名列表|别名|看看别名|有哪些别名)[。!！?？]?$", t):
        return ("tool", "alias", {"action": "list"})
    m = re.match(r"^(?:忘记|删掉别名)\s*[「\"']?(.+?)[」\"']?[。!！?？]?$", t)
    if m and m.group(1).strip() in aliases:
        return ("tool", "alias", {"action": "forget", "phrase": m.group(1).strip()})
    # 别名触发（长的先匹配）
    for ph, cmd in sorted(aliases.items(), key=lambda kv: -len(kv[0])):
        if t == ph or t.rstrip("。!！?？ ") == ph:
            return _alias_to_intent(cmd, "")
        if t.startswith(ph):
            rest = t[len(ph):].strip(" ，,。!！?？")
            return _alias_to_intent(cmd, rest)
    # 讲笑话：4B 自由发挥常把「猫数星星/冰箱剩芝士」当笑话，这里直接给干净的
    if re.search(r"(讲|说|来)(个|一个|点)?(冷笑话|笑话|段子)|逗(我|我笑|笑)|来点乐子", t):
        return ("reply", _joke_reply())
    # 时间 / 日期
    if re.search(r"(现在几点|几点了|什么时间|报时|当前时间|现在时间|现在是什么时候|现在几点钟)", t):
        return ("reply", "先生，现在是 " + time.strftime("%H:%M") + "。")
    # 昨天 / 明天 / 后天：模型自己算日子会算错，直接算给它
    m_rel = re.match(r"^(?:那|那么|还有)?(前天|昨天|今天|明天|后天)(?:呢|几号|星期几|周几|礼拜几)?[。!！?？]?$", t)
    if m_rel and m_rel.group(1) != "今天":
        word = m_rel.group(1)
        off = {"前天": -2, "昨天": -1, "明天": 1, "后天": 2}[word]
        d = time.localtime(time.time() + off * 86400)
        return ("reply", "先生，%s是 %s，%s。" % (word, time.strftime("%Y-%m-%d", d), _WEEK[d.tm_wday]))
    if re.search(r"(昨天|明天|后天|前天).*(几号|星期|周几|礼拜|日期|哪天|几月)", t):
        off = 0
        for w, k in (("前天", -2), ("昨天", -1), ("明天", 1), ("后天", 2)):
            if w in t:
                off = k
                break
        d = time.localtime(time.time() + off * 86400)
        return ("reply", "先生，%s是 %s，%s。" % ("昨天" if off == -1 else "明天" if off == 1 else
                                              "前天" if off == -2 else "后天",
                                              time.strftime("%Y-%m-%d", d), _WEEK[d.tm_wday]))
    if re.search(r"(今天几号|今天日期|今天是什么日子|几月几号|几号了|今天几月|现在(是)?几月|几月了|今天星期|星期几|"
                 r"礼拜几|周几|今天周|今天礼拜|今天是哪天|今年是哪一?年|今年什么年|哪一年)",
                 t):
        n = time.localtime()
        return ("reply", "先生，今天是 %s，%s。" % (time.strftime("%Y-%m-%d", n), _WEEK[n.tm_wday]))
    if re.match(r"^(系统状态|电脑状态|电脑卡不卡|看看系统|系统情况)[。!！?？]?$", t):
        return ("tool", "sys_status", {})
    if re.search(r"(最占内存|占内存|内存占用|哪个程序占)", t):
        return ("tool", "sys_status", {})
    if re.search(r"(python|node|git).*(版本|version)", t, re.I):
        return ("tool", "env_check", {})
    if re.search(r"(批量|全部|都).*(转|转换|改).*(webp|jpg|jpeg|png)", t, re.I) or re.search(r"转成\s*webp", t, re.I):
        folder = "Desktop"
        for k, v in (("桌面", "Desktop"), ("下载", "Downloads"), ("文档", "Documents"), ("图片", "Pictures")):
            if k in t:
                folder = v
                break
        return ("tool", "batch_convert", {"source": folder})
    if re.search(r"(看看?|看下|读).{0,2}屏幕|屏幕上?(有|是)?什么|屏幕文字", t):
        return ("tool", "screen_ocr", {})
    if re.search(r"窗口.{0,4}(按钮|控件|有什么|有什么按钮)|当前窗口", t):
        return ("tool", "list_window", {})
    if re.search(r"桌面.{0,3}(有什么|有哪些|文件)", t) or re.match(r"^(桌面|桌面文件)[。!！?？]?$", t):
        return ("tool", "list_dir", {"path": "Desktop"})
    # 打开 X（本地直接开，不等模型）
    m = re.match(r"^(?:帮我)?(?:打开|启动|开启|开一下)\s*(.+?)[。.!！]?$", t)
    if m and m.group(1).strip():
        return ("tool", "launch", {"name": m.group(1).strip()})
    # 删除 X（走确认）
    m = re.match(r"^(?:帮我)?(?:删掉|删除|删了|去掉|干掉)\s*(.+?)[。.!！]?$", t)
    if m and m.group(1).strip():
        return ("tool", "delete_file", {"path": _desk_name(m.group(1).strip())})
    return None


def _alias_to_intent(cmd, rest):
    """把别名对应的命令（如「打开记事本」）翻成工具调用。"""
    c = str(cmd or "").strip()
    m = re.match(r"^(?:打开|启动|开启|开一下)\s*(.+)$", c)
    if m:
        return ("tool", "launch", {"name": (m.group(1).strip() + (" " + rest if rest else "")).strip()})
    m = re.match(r"^(?:删掉|删除|删了)\s*(.+)$", c)
    if m:
        return ("tool", "delete_file", {"path": _desk_name(m.group(1).strip())})
    for t in TOOLS:
        if t["function"]["name"] == c:
            return ("tool", c, {})
    return ("reply", "别名「%s」对应的「%s」我还做不了，教我换成打开/删除之类的动作吧。" % (c, c))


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

    if queue is None:
        last_user = next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), "")
        fi = _fast_intent(last_user)
        if fi and fi[0] == "reply":
            emit({"type": "delta", "text": fi[1]})
            messages.append({"role": "assistant", "content": fi[1]})
            emit({"type": "done", "history": visible(messages)})
            return
        if fi and fi[0] == "tool":
            # 本地秒答直接构造一次工具调用（走正常的卡片 / 确认 / 汇总流程）
            _, tname, targs = fi
            fake = {"id": "call_fast", "type": "function",
                    "function": {"name": tname, "arguments": json.dumps(targs, ensure_ascii=False)}}
            messages.append({"role": "assistant", "content": "", "tool_calls": [fake]})
            queue = [(tname, targs, "call_fast")]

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
                # 多步任务：模型常把第二步「用嘴做完」（"已经放进待办了"）却没真的调工具
                _lu = next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), "")
                if not nudge_used and _claims_done_without_tool(_lu, content, executed):
                    nudge_used = True
                    emit({"type": "delta_reset"})
                    _hint = _next_step_hint(_lu, executed, list(executed.values())[-1] if executed else "") or \
                        "剩下的那一步请直接输出 <tool_call> 调用工具，别用嘴说做完。"
                    mm = messages[:-1] + [{"role": "user", "content": _hint}]
                    msg2 = llm_stream(cfg, mm, lambda t: emit({"type": "delta", "text": t}))
                    _c2 = (msg2.get("content") or "")
                    _calls = msg2.get("tool_calls") or []
                    if not _calls and "<tool_call" in _c2:
                        _clean, _parsed = parse_text_tool_calls(_c2)
                        msg2["content"] = _clean
                        _calls = [{"id": "call_" + uuid.uuid4().hex[:8], "type": "function",
                                   "function": {"name": n, "arguments": json.dumps(a, ensure_ascii=False)}}
                                  for n, a in _parsed]
                        msg2["tool_calls"] = _calls
                    if _calls:
                        messages.append(msg2)
                        _ran = False
                        for call in _calls:
                            fn = call.get("function", {})
                            try:
                                _args = json.loads(fn.get("arguments") or "{}")
                            except Exception:
                                _args = {}
                            _nm = fn.get("name", "")
                            _cid = call.get("id") or "call_x"
                            emit({"type": "tool", "id": _cid, "name": _nm, "args": _args})
                            _res = run_tool(_nm, _args, confirm)
                            if _res.get("need_confirm"):
                                emit({"type": "tool_result", "id": _cid, "ok": False, "confirm": True,
                                      "output": _res.get("prompt", "需要确认")})
                                _ran = False
                                break
                            executed[_tk(_nm, _args)] = _res.get("output", "")
                            messages.append({"role": "tool", "tool_call_id": _cid,
                                             "content": _res.get("output", "")})
                            emit({"type": "tool_result", "id": _cid, "ok": bool(_res.get("ok")),
                                  "output": _res.get("output", "")})
                            _ran = True
                        if _ran:
                            continue
                    if _c2.strip():
                        messages[-1] = {"role": "assistant", "content": _c2.strip()}
                        emit({"type": "delta", "text": _c2.strip()})
                        emit({"type": "done", "history": visible(messages)})
                        return
                    emit({"type": "delta", "text": content})

                delib = bool(msg.pop("_delib", False))
                                # 闲聊里编出具体物品/食物（4B 拗不过想象力）：换一句话再说，别说这些
                if not nudge_used and _invents_things(next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), ""), content):
                    nudge_used = True
                    emit({"type": "delta_reset"})
                    mm = messages[:-1] + [{"role": "user", "content": "刚才那句提到了咖啡/冰箱/菜这些具体东西，先生没问这些，你也不知道。重说一句，只说确实知道的，别编。"}]
                    msg2 = llm_stream(cfg, mm, lambda t: emit({"type": "delta", "text": t}))
                    c2 = (msg2.get("content") or "").strip()
                    _ask = next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), "")
                    if c2 and _invents_things(_ask, c2) and re.search(r"笑话|段子|逗", _ask or ""):
                        c2 = _joke_reply()          # 重说还编 → 用干净的笑话库
                        emit({"type": "delta_reset"})
                        emit({"type": "delta", "text": c2})
                    if c2 and not (msg2.get("tool_calls") or []):
                        messages[-1] = {"role": "assistant", "content": c2}
                        emit({"type": "done", "history": visible(messages)})
                        return
                    emit({"type": "delta", "text": content})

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
        if p == "/api/voice":
            return self._send(200, _voice_get())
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

        if p == "/api/voice":
            return self._send(200, _voice_set(data.get("jarvis"), data.get("me")))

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
