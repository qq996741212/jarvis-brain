# -*- coding: utf-8 -*-
"""教蒸馏用的「老师」模型的唯一配置点。

老师：本地 Qwen4-35B-A3B-abliterated（Huihui 无审版，GGUF IQ1_M 两分片 22.3 GB）
  llama-server: http://127.0.0.1:8099/v1 （OpenAI 兼容，--reasoning off）
  model 别名   : qwen4-35b-a3b-abliterated
  起服务       : 本模块 ensure_server() 自动拉起（探测不到就在后台起 llama-server，等它 ready）
  实测         : 3060 Ti + 10 核 CPU，prompt ~4.6 t/s，生成 ~6 t/s（22 GB 模型超出 32 GB 内存时会走 mmap）
备胎（本地服务起不来 / 没配时）：OpenUncensored 的 qwen4-35b-a3b-uncensored（OU_API_KEY），
      再兜底创艺坊 claude-sonnet-5-5（YICIYUANG_CLAUDE_API_KEY）。没 key 的备胎直接跳过，不浪费重试。

调用前必须核对响应里的 model 字段，确认真是这个老师（防止被路由到别的模型）。
"""
import json, os, subprocess, time, urllib.error, urllib.request

ENV_PATH = r"C:\Users\li\AppData\Local\hermes\.env"

LLAMA_SERVER = os.environ.get("TEACHER_LLAMA_SERVER") or \
    r"C:\Users\li\AppData\Local\hermes\tools\llamacpp-cuda-12969-win32-x64\llama-server.exe"
LOCAL_MODEL = os.environ.get("TEACHER_GGUF") or \
    r"E:\141. Huihui-Qwen4-35B-A3B-abliterated-GGUF 无审查\UD-IQ2_S\Qwen4-35B-A3B-UD-IQ2_S-00001-of-00002.gguf"
LOCAL_PORT = int(os.environ.get("TEACHER_PORT") or 8099)
LOCAL_ALIAS = "qwen4-35b-a3b-abliterated"
SERVER_LOG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs", "teacher_server.log")

TEACHER = {
    "name": "qwen4-35b-a3b-abliterated",
    "base": "http://127.0.0.1:%d/v1" % LOCAL_PORT,
    "model": os.environ.get("TEACHER_MODEL") or LOCAL_ALIAS,
    "key_env": None,
    "expect": "qwen4",
    "local": True,
}
FALLBACK = {
    "name": "qwen4-35b-a3b-uncensored (OpenUncensored)",
    "base": "https://api.openuncensored.com/v1",
    "model": "qwen4-35b-a3b-uncensored",
    "key_env": "OU_API_KEY",
    "expect": "qwen4",
}
FALLBACK2 = {
    "name": "claude-sonnet-5-5",
    "base": "https://api.yiciyuang.com/v1",
    "model": "claude-sonnet-5-5",
    "key_env": "YICIYUANG_CLAUDE_API_KEY",
    "expect": "claude-sonnet-5-5",
    "temp_ok": False,               # 创艺坊的 claude 不接受非默认 temperature
}


def _env():
    e = dict(os.environ)
    try:
        for line in open(ENV_PATH, encoding="utf-8", errors="ignore"):
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.strip().split("=", 1)
                e.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except Exception:
        pass
    return e


def _local_alive(base, timeout=3):
    try:
        with urllib.request.urlopen(base.rstrip("/") + "/models", timeout=timeout) as r:
            j = json.load(r)
        return bool(j.get("data") or j.get("models"))
    except Exception:
        return False


def ensure_server(wait=300):
    """本地老师服务没起就起一个（llama-server，22 GB 加载需要几十秒）。返回是否可用。"""
    base = TEACHER["base"]
    if _local_alive(base):
        return True
    if not os.path.isfile(LLAMA_SERVER) or not os.path.isfile(LOCAL_MODEL):
        return False
    try:
        os.makedirs(os.path.dirname(SERVER_LOG), exist_ok=True)
        logf = open(SERVER_LOG, "ab")
        args = [LLAMA_SERVER, "-m", LOCAL_MODEL, "--alias", LOCAL_ALIAS,
                "-c", "8192", "-t", "8", "--port", str(LOCAL_PORT), "--host", "127.0.0.1",
                "-np", "1", "--reasoning", "off", "-ctk", "q8_0", "-ctv", "q8_0"]
        kw = {"stdout": logf, "stderr": logf, "stdin": subprocess.DEVNULL}
        if os.name == "nt":
            kw["creationflags"] = 0x00000008 | 0x08000000   # DETACHED_PROCESS | CREATE_NO_WINDOW
        subprocess.Popen(args, **kw)
    except Exception:
        return False
    t0 = time.time()
    while time.time() - t0 < wait:
        time.sleep(3)
        if _local_alive(base):
            return True
    return False


def _call(cfg, prompt, max_tokens, temperature, timeout, extra):
    env = _env()
    key = env.get(cfg["key_env"]) if cfg.get("key_env") else None
    if cfg.get("key_env") and not key:
        raise RuntimeError("no key: %s" % cfg["key_env"])
    if cfg.get("local"):
        ensure_server()
    body = {"model": cfg["model"], "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens}
    if temperature is not None and cfg.get("temp_ok", True):
        body["temperature"] = temperature
    if extra:
        body.update(extra)
    hdrs = {"Content-Type": "application/json", "User-Agent": "curl/8.5.0"}
    if key:
        hdrs["Authorization"] = "Bearer " + key
    req = urllib.request.Request(cfg["base"].rstrip("/") + "/chat/completions",
                                 data=json.dumps(body).encode("utf-8"), headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        j = json.load(r)
    got = (j.get("model") or "").lower()
    if cfg["expect"].lower() not in got:
        raise RuntimeError("老师不对：期望含 %r，实际 %r" % (cfg["expect"], j.get("model")))
    msg = j["choices"][0]["message"]
    text = msg.get("content") or ""
    if isinstance(text, list):
        text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
    return text.strip(), j


def lanes():
    """有资格上路线的老师们（本地优先；缺 key 的备胎跳过）。"""
    env = _env()
    out = []
    for cfg in (TEACHER, FALLBACK, FALLBACK2):
        if cfg.get("key_env") and not env.get(cfg["key_env"]):
            continue
        out.append(cfg)
    return out


def ask(prompt, max_tokens=2000, temperature=0.7, timeout=1800, extra=None, retries=2):
    """向老师提问，返回 (text, meta)。本地 Qwen4 优先；它起不来才走云端备胎。"""
    last = None
    for cfg in lanes():
        for i in range(retries + 1):
            try:
                text, j = _call(cfg, prompt, max_tokens, temperature, timeout, extra)
                if text:
                    u = j.get("usage") or {}
                    return text, {"teacher": cfg["name"], "model": j.get("model"),
                                  "cost": u.get("cost"), "usage": u}
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", "replace")[:160]
                except Exception:
                    pass
                last = "HTTP %s %s" % (exc.code, detail)
                if exc.code in (401, 402, 403):
                    break                      # 这个老师没额度/没权限，换下一个
            except Exception as exc:
                last = repr(exc)[:200]
            time.sleep(1.5 * (i + 1))
    raise RuntimeError("teacher failed: %s" % last)


if __name__ == "__main__":
    t, meta = ask("用一句话说说你是谁", max_tokens=60)
    print(t)
    print(meta)
