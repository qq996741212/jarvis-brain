# -*- coding: utf-8 -*-
"""29 项单步工具选择覆盖（验收脚本，别放 scratch——scratch 24h 会清）。

用法: python toolcov.py jarvis-v14
"""
import json, os, re, subprocess, sys, urllib.request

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

CASES = [
    ("run_cmd", "运行命令 ipconfig 看看网络配置"),
    ("read_file", "读一下桌面上的 123123.txt 写了什么"),
    ("write_file", "把「明天九点开会」写进桌面的 提醒.txt"),
    ("list_dir", "看看下载文件夹里有什么文件"),
    ("web_fetch", "帮我抓一下 https://example.com 这个网页的内容"),
    ("remember", "记住我喜欢黑色主题"),
    ("screenshot", "截个屏"),
    ("click_text", "点一下「保存」按钮"),
    ("fill_csv_links", "把桌面 图片链接.xlsx 里的链接填到 印尼QQ5白量目录.csv 里"),
    ("screen_ocr", "看看屏幕上有什么"),
    ("type_text", "往当前输入框里打：你好先生"),
    ("hotkey", "按 ctrl+s 保存"),
    ("window", "列一下现在开了哪些窗口"),
    ("find_files", "找一下桌面名字带 截图 的文件"),
    ("file_op", "在桌面建个文件夹叫 项目A"),
    ("delete_file", "删掉桌面上的 test.txt"),
    ("archive", "把桌面的 项目A 文件夹打成 zip"),
    ("clipboard", "看看剪贴板里是什么"),
    ("sys_status", "电脑现在什么状态"),
    ("proc", "查一下 11434 端口谁在用"),
    ("launch", "打开计算器"),
    ("alias", "以后我说收工就是关闭窗口"),
    ("memo", "记一下：明天上午交稿"),
    ("git_op", "看看 jarvis-brain 仓库的状态"),
    ("net", "本机 IP 是多少"),
    ("env_check", "查 Python 和 Node 版本"),
    ("batch_convert", "把桌面图片批量转成 webp，先给清单"),
    ("log_tail", "看看 jarvis.log 最后 20 行"),
    ("list_window", "当前窗口有什么按钮"),
]


def ask(q):
    body = {"model": MODEL, "messages": [{"role": "system", "content": SYS}, {"role": "user", "content": q}],
            "stream": False, "think": False,
            "options": {"temperature": 0.6, "top_p": 0.9, "num_ctx": 8192, "num_predict": 180,
                        "repeat_penalty": 1.1, "repeat_last_n": 128}}
    req = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=json.dumps(body, ensure_ascii=False).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read().decode()).get("message", {}).get("content", "")


ok = 0
det = []
for want, q in CASES:
    c = ask(q)
    m = re.search(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", c, re.S) or re.search(r"<tool_call>\s*(\{.*\})", c, re.S)
    got = None
    if m:
        try:
            got = json.loads(m.group(1)).get("name")
        except Exception:
            got = "BADJSON"
    good = (got == want)
    ok += good
    det.append((want, got, good, c[:140].replace("\n", " | ")))
    print("%-22s %-4s want=%-16s got=%s" % (q[:22], "OK" if good else "FAIL", want, got), flush=True)
print("\nTOTAL %d/%d" % (ok, len(CASES)))
json.dump(det, open(os.path.join(HERE, "toolcov_%s.json" % MODEL), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)
