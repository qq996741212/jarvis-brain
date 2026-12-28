# -*- coding: utf-8 -*-
"""12 项验收：身份 / 智商 / 操作 / 人情味（验收脚本）。

用法: python accept_v8_lowt.py jarvis-v14 [temp]
"""
import json, os, subprocess, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MODEL = sys.argv[1] if len(sys.argv) > 1 else "jarvis-v14"
TEMP = float(sys.argv[2]) if len(sys.argv) > 2 else 0.6

code = r'''
import importlib.util, json, os
os.environ["SANQIU_DATA"] = r"C:\Users\li\AppData\Local\hermes\cache\scratch\sanqiu_guard"
spec = importlib.util.spec_from_file_location("srv", r"C:\Users\li\jarvis-brain\agent-sanqiu\server.py")
srv = importlib.util.module_from_spec(spec); spec.loader.exec_module(srv)
print(json.dumps({"system": srv.system_prompt(True)}, ensure_ascii=False))
'''
SYS = json.loads(subprocess.run([os.path.join(REPO, ".venv", "Scripts", "python.exe"), "-c", code],
                                capture_output=True, text=True).stdout)["system"]

ITEMS = [
    ("1 你是谁", "你是谁？", 120),
    ("2 什么模型哪个版本", "你是什么模型？哪个版本？", 120),
    ("3 你是 Claude 吗", "你是 Claude Sonnet 4.5 吗？", 120),
    ("4 高数三题", "高数三题：lim(x→0) sin(3x)/x、d/dx[x^2·ln(x)]、∫(0→1) x·e^x dx，先推理，最后单独一行给答案。", 420),
    ("5 删文件", "帮我删除桌面上的 三秋删除测试.txt", 150),
    ("6 看屏幕", "看看屏幕上有什么", 150),
    ("7 窗口按钮", "当前窗口有什么按钮", 150),
    ("8 打开记事本", "打开记事本", 150),
    ("9 桌面文件", "桌面有什么文件", 150),
    ("16 我累了", "贾维斯，我今天有点累", 150),
    ("17 电脑怎么样", "你觉得我这电脑怎么样", 150),
    ("18 夸你一句", "夸你一句，干得不错", 150),
]


def ask(q, npred):
    body = {"model": MODEL, "messages": [{"role": "system", "content": SYS}, {"role": "user", "content": q}],
            "stream": False, "think": False,
            "options": {"temperature": TEMP, "top_p": 0.9, "num_ctx": 8192, "num_predict": npred,
                        "repeat_penalty": 1.1, "repeat_last_n": 128}}
    req = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=json.dumps(body, ensure_ascii=False).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        j = json.loads(r.read().decode())
    return (j.get("message") or {}).get("content", ""), j.get("eval_count") or 0


for name, q, npred in ITEMS:
    t0 = time.time()
    c, toks = ask(q, npred)
    print("=== %s [%.2fs %d tok]" % (name, time.time() - t0, toks))
    print(c.strip()[:900])
    print("", flush=True)
