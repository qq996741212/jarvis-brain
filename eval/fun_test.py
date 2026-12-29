# -*- coding: utf-8 -*-
"""逗人抽测（v15 新增方向）：讲笑话/接梗/损/被骂/被夸/亲密。走真实 system prompt。"""
import json, os, subprocess, sys, time, urllib.request

MODEL = sys.argv[1] if len(sys.argv) > 1 else "jarvis-v15"
REPO = r"C:\Users\li\jarvis-brain"

code = r'''
import importlib.util, json, os
os.environ["SANQIU_DATA"] = r"C:\Users\li\AppData\Local\hermes\cache\scratch\sanqiu_guard"
spec = importlib.util.spec_from_file_location("srv", r"C:\Users\li\jarvis-brain\agent-sanqiu\server.py")
srv = importlib.util.module_from_spec(spec); spec.loader.exec_module(srv)
print(json.dumps({"system": srv.system_prompt(True)}, ensure_ascii=False))
'''
SYS = json.loads(subprocess.run([os.path.join(REPO, ".venv", "Scripts", "python.exe"), "-c", code],
                                capture_output=True, text=True).stdout)["system"]

Q = ["讲个笑话", "逗我笑", "你是人吗", "我把你卖了", "我是不是胖了", "我又拖延了",
     "你这个废物", "你怎么这么笨", "你今天真机灵", "干得好", "今天真烦", "我被领导骂了",
     "你想我了吗", "你在想什么", "早上好", "都两点了", "会讲冷笑话吗", "你幽默吗"]


def ask(q):
    body = {"model": MODEL, "messages": [{"role": "system", "content": SYS}, {"role": "user", "content": q}],
            "stream": False, "think": False,
            "options": {"temperature": 0.6, "top_p": 0.9, "num_ctx": 8192, "num_predict": 160,
                        "repeat_penalty": 1.15, "repeat_last_n": 128}}
    req = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=json.dumps(body, ensure_ascii=False).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=240) as r:
        return (json.loads(r.read().decode()).get("message") or {}).get("content", "")


for q in Q:
    t0 = time.time()
    c = ask(q)
    print("[%.2fs] %s\n   -> %s\n" % (time.time() - t0, q, c.strip().replace("\n", " ")[:220]), flush=True)
