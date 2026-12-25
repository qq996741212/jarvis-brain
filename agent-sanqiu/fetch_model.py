#!/usr/bin/env python3
"""拉取公开版 jarvis-brain GGUF 并在本机 Ollama 里注册为模型。

用法：
    python fetch_model.py                 # 默认拉 v5，注册为 jarvis-brain
    python fetch_model.py --name jarvis-brain-v5
    python fetch_model.py --url <gguf 直链> --sha256 <校验值> --modelfile-url <Modelfile 直链>

只用 Python 标准库。需要本机已装 Ollama 并可用 `ollama` 命令。
本仓库只公开倒数第三版及更早的 GGUF；最新两版仅作者自用，不提供下载。
"""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request

RELEASE = "https://github.com/qq996741212/jarvis-brain/releases/download/model-v5"
DEFAULT_URL = RELEASE + "/jarvis-brain-v5-q4.gguf"
DEFAULT_SHA_URL = RELEASE + "/jarvis-brain-v5-q4.gguf.sha256"
DEFAULT_MODELFILE_URL = RELEASE + "/Modelfile-v5"
DEFAULT_NAME = "jarvis-brain"
DEFAULT_DIR = os.path.join(os.path.expanduser("~"), ".jarvis-brain", "models")


def log(msg):
    print(msg, flush=True)


def bust(url):
    """GitHub Release 的下载链接会被 CDN 缓存：同名资产覆写后旧内容可能还在。
    加一个查询参数强制走新内容。"""
    if "releases/download" not in url:
        return url
    return url + ("&" if "?" in url else "?") + "t=%d" % int(__import__("time").time())


def download(url, dst, show_progress=True):
    tmp = dst + ".part"
    req = urllib.request.Request(bust(url), headers={"User-Agent": "curl/8.5.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        last = 0
        with open(tmp, "wb") as f:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if show_progress and (done - last >= 50 * 1024 * 1024 or done == total):
                    last = done
                    pct = (done * 100.0 / total) if total else 0
                    log("  %.1f%%  %.0f / %.0f MB" % (pct, done / 1e6, total / 1e6))
    os.replace(tmp, dst)


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(8 * 1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def fetch_expected_sha(sha_url):
    req = urllib.request.Request(sha_url, headers={"User-Agent": "curl/8.5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "ignore").split()[0].strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=DEFAULT_DIR)
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--sha256", default="")
    ap.add_argument("--sha-url", default=DEFAULT_SHA_URL)
    ap.add_argument("--modelfile-url", default=DEFAULT_MODELFILE_URL)
    ap.add_argument("--name", default=DEFAULT_NAME, help="注册到 Ollama 的模型名")
    args = ap.parse_args()

    os.makedirs(args.dir, exist_ok=True)
    gguf = os.path.join(args.dir, os.path.basename(args.url.split("?")[0]))
    mf_path = os.path.join(args.dir, "Modelfile")

    expected = args.sha256
    if not expected:
        try:
            expected = fetch_expected_sha(args.sha_url)
        except Exception as e:
            log("警告：拿不到校验值（%s），只能按文件名判断。" % e)

    need = True
    if os.path.exists(gguf) and expected:
        log("已有 %s，校验中..." % gguf)
        if sha256_of(gguf) == expected.lower():
            log("校验通过，跳过下载。")
            need = False

    if need:
        log("下载 %s" % args.url)
        download(args.url, gguf)
        if expected:
            log("校验 sha256 ...")
            got = sha256_of(gguf)
            if got != expected.lower():
                log("校验失败：期望 %s 实际 %s" % (expected, got))
                sys.exit(1)
            log("校验通过。")

    try:
        download(args.modelfile_url, mf_path, show_progress=False)
    except Exception as e:
        log("警告：Modelfile 没下载到（%s），将用最简 Modelfile。" % e)
        open(mf_path, "w", encoding="utf-8").write("FROM ./%s\n" % os.path.basename(gguf))

    # Modelfile 里的 FROM 指到实际 gguf 路径（同目录即可）
    text = open(mf_path, encoding="utf-8").read()
    lines = []
    for line in text.splitlines():
        if line.strip().upper().startswith("FROM "):
            lines.append("FROM ./" + os.path.basename(gguf))
        else:
            lines.append(line)
    open(mf_path, "w", encoding="utf-8").write("\n".join(lines) + "\n")

    ollama = shutil.which("ollama")
    if not ollama:
        log("没找到 ollama 命令。装好 Ollama 后在本目录执行：ollama create %s -f %s" % (args.name, mf_path))
        sys.exit(1)

    log("ollama create %s -f %s" % (args.name, mf_path))
    r = subprocess.run([ollama, "create", args.name, "-f", mf_path], cwd=args.dir)
    if r.returncode != 0:
        log("ollama create 失败，返回码 %d" % r.returncode)
        sys.exit(r.returncode)

    log("完成。三秋默认用 %s（base http://127.0.0.1:11434/v1）。" % args.name)


if __name__ == "__main__":
    main()
