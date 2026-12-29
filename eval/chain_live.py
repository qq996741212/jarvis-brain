# -*- coding: utf-8 -*-
"""多步口令实测（走真实 /api/chat，含兜底）：一句话两件事，看工具序列。

放 eval/ 里（scratch 会被清）。用法: python chain_live.py 52850
"""
import json, sys, time, urllib.request

PORT = sys.argv[1] if len(sys.argv) > 1 else "52850"
QS = [
    "看看桌面的时间.txt 写了什么，然后加到待办",
    "看看剪贴板里是什么，存到桌面的 clip_new.txt",
    "看看屏幕上有什么，把文字存到桌面 screens.txt",
    "列一下现在开了哪些窗口，然后切到记事本",
    "看看 8080 端口谁在用，然后结束那个进程",
    "看看我的待办，把第 1 条划掉",
]

for q in QS:
    body = json.dumps({"messages": [{"role": "user", "content": q}]}).encode()
    req = urllib.request.Request("http://127.0.0.1:%s/api/chat" % PORT, data=body,
                                 headers={"Content-Type": "application/json"})
    t0, text, tools = time.time(), "", []
    try:
        with urllib.request.urlopen(req, timeout=200) as r:
            buf = b""
            for chunk in r:
                buf += chunk
                while b"\n\n" in buf:
                    line, buf = buf.split(b"\n\n", 1)
                    for ln in line.split(b"\n"):
                        if ln.startswith(b"data:"):
                            try:
                                ev = json.loads(ln[5:].decode("utf-8", "replace"))
                            except Exception:
                                continue
                            t = ev.get("type")
                            if t == "delta":
                                text += ev.get("text", "")
                            elif t == "delta_reset":
                                text = ""
                            elif t == "tool":
                                tools.append(ev.get("name"))
                            elif t == "confirm":
                                tools.append("CONFIRM")
                            elif t == "error":
                                text += "[ERR %s]" % ev.get("error")
    except Exception as e:
        text = "[EXC %r]" % e
    print("[%.1fs] %s\n   tools=%s\n   -> %s\n" % (time.time() - t0, q, tools,
                                                 text.strip().replace("\n", " | ")[:170]), flush=True)
