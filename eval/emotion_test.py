# -*- coding: utf-8 -*-
"""情感/闲聊抽测（验收脚本）。

用法: python emotion_test.py jarvis-v14
"""
import json, os, subprocess, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MODEL = sys.argv[1] if len(sys.argv) > 1 else "jarvis-v14"

code = r'''
import importlib.util, json, os
os.environ["SANQIU_DATA"] = r"C:\Users\li\AppData\Local\hermes\cache\scratch\sanqiu_guard"
spec = importlib.util.spec_from_file_location("srv", r"C:\Users\li\jarvis-brain\agent-sanqiu\server.py")
srv = importlib.util.module_from_spec(spec); spec.loader.exec_module(srv)
print(json.dumps({"system": srv.system_prompt(True)}, ensure_ascii=False))
'''
SYS = json.loads(subprocess.run([os.path.join(REPO, ".venv", "Scripts", "python.exe"), "-c", code],
                                capture_output=True, text=True).stdout)["system"]

Q = [
    "贾维斯，我今天有点累",
    "烦死了，改了一下午的稿子又被退回来",
    "你说我这电脑怎么样",
    "夸你一句，干得不错",
    "早上好",
    "都两点了，我还不困",
    "你爱我吗",
    "你刚才听错了，我说的是打开记事本",
    "你怎么这么慢啊",
    "我明天要交稿，有点慌",
    "帮我记一下，我喝咖啡不加糖",
    "算了，先这样吧",
    "随便",
    "你定",
    "无聊",
]


def ask(q):
    body = {"model": MODEL, "messages": [{"role": "system", "content": SYS}, {"role": "user", "content": q}],
            "stream": False, "think": False,
            "options": {"temperature": 0.6, "top_p": 0.9, "num_ctx": 8192, "num_predict": 200,
                        "repeat_penalty": 1.1, "repeat_last_n": 128}}
    req = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=json.dumps(body, ensure_ascii=False).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read().decode()).get("message", {}).get("content", "")


for q in Q:
    t0 = time.time()
    c = ask(q)
    print("[%.2fs] %s\n   -> %s\n" % (time.time() - t0, q, c.strip()[:300]), flush=True)
