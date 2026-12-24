"""Locations for bundled read-only assets and per-user downloaded GGUF files."""
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
FROZEN = bool(getattr(sys, "frozen", False))
MODELS = Path(os.environ["LOCALAPPDATA"]) / "MicrosoftPinyinAssistant" / "models"
LEGACY_MODELS = Path.home() / "PersonalIME/deps/local-model"
RUNTIME = ROOT / ("runtime" if FROZEN else ".cache/standalone/runtime") / "b11756"

def server_path():
    if not FROZEN and not (RUNTIME / "llama-server.exe").is_file():
        return LEGACY_MODELS / "b11756/llama-server.exe"
    return RUNTIME / "llama-server.exe"

def installed_models():
    files = [*MODELS.glob("*.gguf"), *MODELS.glob("*/*.gguf")]
    if not FROZEN:
        files.extend(LEGACY_MODELS.glob("*.gguf"))
    return sorted(files, key=lambda p: (p.parent == LEGACY_MODELS, p.name.casefold(), str(p)))
