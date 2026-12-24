"""Own one loopback-only llama.cpp server per loaded model."""
import http.client
import json
import math
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import threading
import time

import win32job

from .resources import MODELS, installed_models, server_path

SERVER = server_path()
DEFAULT_PROMPT_CACHE_MB = 512
MAX_PROMPT_CACHE_MB = 2**31 - 1  # llama.cpp parses --cache-ram as a signed 32-bit integer.


def devices():
    try:
        result = subprocess.run([str(SERVER), "--list-devices"], capture_output=True,
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return []
    output = (result.stdout + result.stderr).decode("utf-8", "replace")
    return re.findall(r"^\s*(Vulkan\d+):\s*([^\n]+)", output, re.MULTILINE)


class Backend:
    def __init__(self, model, device, *, prompt_cache_mb=DEFAULT_PROMPT_CACHE_MB):
        if type(prompt_cache_mb) is not int or not 0 <= prompt_cache_mb <= MAX_PROMPT_CACHE_MB:
            raise ValueError("提示缓存上限须为有效的非负整数")
        self.model = Path(model).resolve()
        self.device = device
        self.prompt_cache_mb = prompt_cache_mb
        self.process = None
        self.group = None
        self.key = secrets.token_hex(24)
        self.lock = threading.Lock()
        self.active = None
        self.active_token = None

    def request(self, path, data=None, timeout=5, cancelled=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            body = None if data is None else json.dumps(data, ensure_ascii=False).encode()
            connection.connect()
            if cancelled is not None:
                with self.lock:
                    if cancelled.is_set():
                        raise InterruptedError("上下文已改变")
                    self.active = connection
                    self.active_token = cancelled
            connection.request("GET" if body is None else "POST", path, body,
                               {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"})
            resp = connection.getresponse()
            raw = resp.read(1_048_577)
            if resp.status != 200 or len(raw) > 1_048_576:
                raise RuntimeError(f"模型服务返回 HTTP {resp.status}")
            return json.loads(raw)
        finally:
            with self.lock:
                if self.active is connection:
                    self.active = self.active_token = None
            connection.close()

    def interrupt(self, token=None):
        with self.lock:
            conn = self.active
            if conn and conn.sock and (token is None or token is self.active_token):
                try:
                    conn.sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def start(self, cancelled=None):
        if not self.model.is_file() or self.model.suffix.lower() != ".gguf":
            raise ValueError("请选择现有的 GGUF 模型文件")
        if not SERVER.is_file():
            raise FileNotFoundError("缺少本机 llama-server.exe")
        if self.device != "CPU" and not re.fullmatch(r"Vulkan\d+", self.device):
            raise ValueError("推理设备无效")
        with socket.socket() as port:
            port.bind(("127.0.0.1", 0))
            self.port = port.getsockname()[1]
        args = [str(SERVER), "-m", str(self.model), "--host", "127.0.0.1", "--port", str(self.port),
                "--api-key", self.key, "--parallel", "1", "-c", "2048",
                "--cache-ram", str(self.prompt_cache_mb), "--log-disable"]
        if self.device == "CPU":
            args += ["--device", "none", "-ngl", "0", "-t", str(min(8, os.cpu_count() or 4))]
        else:
            # Keep the input embedding on the same GPU when reading the GGUF without mmap.
            args += ["--device", self.device, "-ngl", "99", "--split-mode", "none",
                     "--load-mode", "none", "--override-tensor", rf"^token_embd\.weight$={self.device}"]
        try:
            self.group = win32job.CreateJobObject(None, "")
            info = win32job.QueryInformationJobObject(self.group, win32job.JobObjectExtendedLimitInformation)
            info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(self.group, win32job.JobObjectExtendedLimitInformation, info)
            self.process = subprocess.Popen(args, cwd=SERVER.parent, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
            win32job.AssignProcessToJobObject(self.group, int(self.process._handle))
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                if cancelled and cancelled.is_set():
                    raise InterruptedError("已取消加载")
                if self.process.poll() is not None:
                    raise RuntimeError(f"加载模型失败，退出码 {self.process.returncode}")
                try:
                    ready = self.request("/health", timeout=.5).get("status") == "ok"
                except (OSError, RuntimeError, http.client.HTTPException):
                    ready = False
                if ready:
                    data = self.complete("今天", 1)
                    if not any(step.get("top_logprobs") for step in data.get("completion_probabilities", [])):
                        raise RuntimeError("模型未返回 token 概率")
                    return self
                time.sleep(.12)
            raise TimeoutError("加载模型超时")
        except BaseException:
            self.close()
            raise

    def complete(self, prompt, n=5, cancelled=None):
        return self.request("/completion", {"prompt": prompt, "n_predict": n, "n_probs": 24,
            "temperature": 0, "cache_prompt": True, "post_sampling_probs": False}, timeout=8, cancelled=cancelled)

    def continuation_score(self, prefix, text, cancelled):
        """Sum pre-sampling log probabilities along the service's exact constrained decoding of text."""
        # Re-evaluate the prefix for each comparison. Reusing a partially cached
        # prompt can change the greedy tokenization of identical suffix bytes,
        # so a previous edit would affect this edit's score. RecentReview still
        # memoizes completed scores within the same edit.
        data = self.request("/completion", {
            "prompt": prefix or "\n", "grammar": "root ::= " + json.dumps(text, ensure_ascii=False),
            "n_predict": min(64, len(text.encode("utf-8")) + 1), "n_probs": 1,
            "temperature": 0, "cache_prompt": False, "post_sampling_probs": False,
        }, timeout=8, cancelled=cancelled)
        if data.get("content") != text:
            return None
        target = text.encode("utf-8")
        consumed = bytearray()
        score = 0.0
        for token in data.get("completion_probabilities", ()):
            consumed.extend(token.get("bytes", ()))
            score += token["logprob"]
            if consumed == target:
                return score if math.isfinite(score) else None
        return None

    def close(self):
        if self.group:
            self.group.Close()
            self.group = None
        if self.process:
            if self.process.poll() is None:
                self.process.terminate()
            self.process.wait(timeout=5)
            self.process = None

