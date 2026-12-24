"""English vocabulary completion for mixed Chinese and English input."""
from bisect import bisect_left
import re

import json
import os
from pathlib import Path

from .continuation import Suggestion
from .resources import FROZEN, ROOT


def profile_data():
    if override := os.environ.get("IME_MICROSOFT_PROFILE"):
        return Path(override) / "personal_data"
    if not FROZEN:
        legacy = Path.home() / "PersonalIME" / "Rime" / "personal_data"
        if (legacy / "english.tsv").is_file():
            return legacy
    return ROOT / "assets" / "english"


# Canonical casing for technical terms that the general English list may lack.
TERMS = ("PyTorch", "Python", "GitHub", "OpenCV", "PowerPoint", "YOLO", "CUDA",
         "NumPy", "TensorFlow", "Windows", "Excel", "Markdown", "JavaScript")


def separated(left, text):
    if re.search(r"[A-Za-z0-9]$", left) and re.match(r"[A-Za-z0-9]", text):
        return " " + text
    return text


class Engine:
    def __init__(self):
        data = profile_data()
        self.warnings = []
        try:
            self.settings = json.loads((data / "settings.json").read_text("utf-8-sig"))
            if not isinstance(self.settings, dict):
                raise ValueError("无效配置")
        except (ValueError, OSError):
            self.settings = {}
            self.warnings.append("外部英文设置不可用，使用默认值")
        try:
            self.words = dict(line.split("\t", 1) for line in
                              (data / "english.tsv").read_text("utf-8").splitlines() if "\t" in line)
        except (OSError, UnicodeError):
            self.words = {}
            self.warnings.append("外部英文词表不可用，仅使用内置词")
        self.words.update((word.casefold(), word) for word in TERMS)
        self.sorted_words = sorted(self.words)
        self.vocabulary = frozenset(self.words)

    def complete(self, raw):
        query = raw.replace("'", "").replace("’", "").casefold()
        if not re.fullmatch("[a-z]{2,32}", query):
            return None
        if query in self.words:
            return self.words[query]
        for term in TERMS:
            if term.casefold().startswith(query):
                return term
        if len(query) < 4:
            return None
        start = bisect_left(self.sorted_words, query)
        matches = []
        for i in range(start, min(len(self.sorted_words), start + 128)):
            word = self.sorted_words[i]
            if not word.startswith(query):
                break
            matches.append(word)
        if matches:
            return self.words[min(matches, key=lambda w: (len(w), w))]

    def completion(self, left, right):
        # Offer English completion only on literal text already committed.
        token = re.search(r"(?<![A-Za-z0-9_])[A-Za-z]{2,32}$", left)
        if token and self.settings.get("english", True) and not re.match(r"[A-Za-z0-9_]", right):
            prefix = token.group()
            word = self.complete(prefix)
            technical = word in TERMS and word != prefix
            partial = len(prefix) >= 4 and prefix.casefold() not in self.words
            if word and (technical or partial):
                return Suggestion(word, word, "英文", prefix)
        return None
