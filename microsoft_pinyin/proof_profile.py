"""Read model-specific offline results without using another model for inference."""
import hashlib
from http.client import HTTPException
from functools import lru_cache
import threading
import time
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()

@lru_cache(maxsize=16)
def model_digest(model,size,mtime):
    return digest(model)


def cancellable(backend):
    """Abort a synthetic in-flight local request and verify the server still responds."""
    token=threading.Event()
    def generate():
        try:
            backend.request("/completion",{"prompt":"Continue counting: 1, 2, 3,","n_predict":96,"temperature":0},
                            timeout=4,cancelled=token)
        except (OSError,RuntimeError,ValueError,HTTPException):
            pass
    worker=threading.Thread(target=generate)
    worker.start()
    deadline=time.monotonic()+1
    observed=False
    while worker.is_alive() and time.monotonic()<deadline:
        with backend.lock: observed=backend.active_token is token
        if observed: break
        time.sleep(.002)
    token.set()
    backend.interrupt(token)
    worker.join(4.5)
    try:
        return observed and not worker.is_alive() and backend.request("/health",timeout=3).get("status")=="ok"
    except (OSError,ValueError,RuntimeError,HTTPException):
        return False


def measured(model):
    path=ROOT/"proof-model-profiles.json"
    if not path.is_file(): return {}
    try:
        data=json.loads(path.read_text("utf8"))
        for name,saved in data["source"].items():
            if name not in ("recent_proof.py","proof_options.py","proofread.py","backend.py","homophones.py"): return {}
            if digest(ROOT/"microsoft_pinyin"/name)!=saved: return {}
        stat=model.stat()
        fingerprint=model_digest(model,stat.st_size,stat.st_mtime_ns)
        if fingerprint in data["models"]:
            return data["models"][fingerprint]
        for run in data.get("historical",[]):
            if fingerprint in run["models"]:
                return {mode:dict(row,historical=True) for mode,row in run["models"][fingerprint].items()}
        return {}
    except (OSError,KeyError,ValueError):
        return {}

