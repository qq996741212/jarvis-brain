# -*- coding: utf-8 -*-
"""教蒸馏用的「老师」模型的唯一配置点。

老师：Qwen4-35B-A3B 无审版（OpenUncensored 托管的 abliterated 版）
  base  : https://api.openuncensored.com/v1   （OpenAI 兼容）
  model : qwen4-35b-a3b-uncensored            （thinking 默认关；加 reasoning_effort 才开）
  key   : OU_API_KEY（存 hermes .env，绝不写进仓库/日志）
备胎（没有 OU_API_KEY 时）：创艺坊 claude-sonnet-5-5（YICIYUANG_CLAUDE_API_KEY）。

调用前必须核对响应里的 model 字段，确认真是这个老师（防止被路由到别的模型）。
"""
import json, os, time, urllib.error, urllib.request

ENV_PATH = r"C:\Users\li\AppData\Local\hermes\.env"

TEACHER = {
    "name": "qwen4-35b-a3b-uncensored",
    "base": "https://api.openuncensored.com/v1",
    "model": os.environ.get("TEACHER_MODEL") or "qwen4-35b-a3b-uncensored",
    "key_env": "OU_API_KEY",
    "expect": "qwen4",              # 响应 model 字段里必须含这个串
}
FALLBACK = {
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


def _call(cfg, prompt, max_tokens, temperature, timeout, extra):
    env = _env()
    key = env.get(cfg["key_env"])
    if not key:
        raise RuntimeError("no key: %s" % cfg["key_env"])
    body = {"model": cfg["model"], "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens}
    if temperature is not None and cfg.get("temp_ok", True):
        body["temperature"] = temperature
    if extra:
        body.update(extra)
    req = urllib.request.Request(cfg["base"].rstrip("/") + "/chat/completions",
                                 data=json.dumps(body).encode("utf-8"),
                                 headers={"Authorization": "Bearer " + key,
                                          "Content-Type": "application/json",
                                          "User-Agent": "curl/8.5.0"})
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


def ask(prompt, max_tokens=2000, temperature=0.7, timeout=180, extra=None, retries=2):
    """向老师提问，返回 (text, meta)。先走无审版 Qwen4，没有 key 才回落 Claude。"""
    last = None
    for cfg in (TEACHER, FALLBACK):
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
