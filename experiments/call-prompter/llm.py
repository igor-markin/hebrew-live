"""Локальные модели через llama-server (та же сборка llama.cpp, что в замерах 30.11).

Пути можно переопределить переменными CP_SERVER и CP_MODELS.
"""
import json
import os
import subprocess
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
EVAL = os.path.expanduser("~/Dev/hebrew-live/models/mt-eval/llm-2026-11-30")
SERVER = os.environ.get("CP_SERVER", EVAL + "/llama.cpp/build/bin/llama-server")
MODELS_DIR = os.environ.get("CP_MODELS", EVAL + "/models")
MODELS = {
    "1b": "MiLMMT-46-1B-v1.0.Q8_0.gguf",
    "4b": "MiLMMT-46-4B-v1.0.Q4_K_M.gguf",
    "gemma": "gemma-4-E4B-it-Q4_K_M.gguf",
}
PORT = int(os.environ.get("CP_PORT", "8093"))
THREADS = os.environ.get("CP_THREADS", "4")


def post(path, body, timeout=900):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


class Server:
    """Контекстный менеджер: поднимает llama-server с моделью и гасит его на выходе."""

    def __init__(self, key, ctx=8192, log_dir=HERE + "/out"):
        self.key, self.ctx, self.log_dir = key, ctx, log_dir

    def __enter__(self):
        os.makedirs(self.log_dir, exist_ok=True)
        self.log = open(f"{self.log_dir}/server-{self.key}.log", "w")
        t0 = time.time()
        self.p = subprocess.Popen([SERVER, "-m", f"{MODELS_DIR}/{MODELS[self.key]}", "-t", THREADS, "-c", str(self.ctx),
                                   "--port", str(PORT), "--jinja", "-np", "1", "--no-webui", "--temp", "0"],
                                  stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(600):
            time.sleep(0.5)
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=2) as r:
                    if json.loads(r.read()).get("status") == "ok":
                        self.load_sec = round(time.time() - t0, 1)
                        return self
            except Exception:
                if self.p.poll() is not None:
                    raise SystemExit(f"server died, see {self.log_dir}/server-{self.key}.log")
        raise SystemExit("server timeout")

    def __exit__(self, *a):
        self.p.terminate()
        self.p.wait(30)
        self.log.close()


def milmmt(text, src="Russian", dst="Hebrew"):
    """Формат запроса как в приложении (src/hebrew_live/translation.py), без контекста."""
    prompt = f"Translate this from {src} to {dst}:\n{src}: {text}\n{dst}:"
    toks = post("/tokenize", {"content": prompt, "add_special": False, "parse_special": True})["tokens"]
    budget = max(96, min(512, 4 * (len(text) // 3 + 1) + 32))
    t0 = time.time()
    r = post("/completion", {"prompt": toks, "n_predict": budget, "temperature": 0, "top_k": 1, "stop": ["\n"],
                             "cache_prompt": False})
    return dict(text=r["content"].strip(), sec=round(time.time() - t0, 3), n_out=r.get("tokens_predicted"),
                n_in=len(toks), t=r.get("timings", {}))


def chat(user, system=None, max_tokens=700, **extra):
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": user}]
    t0 = time.time()
    body = {"messages": msgs, "temperature": 0, "top_k": 1, "max_tokens": max_tokens,
            "chat_template_kwargs": {"enable_thinking": False}, "cache_prompt": False}
    body.update(extra)
    r = post("/v1/chat/completions", body)
    t = r.get("timings", {})
    return dict(text=(r["choices"][0]["message"].get("content") or "").strip(), sec=round(time.time() - t0, 2),
                finish=r["choices"][0].get("finish_reason"), n_in=r.get("usage", {}).get("prompt_tokens"),
                n_out=r.get("usage", {}).get("completion_tokens"), t=t)
