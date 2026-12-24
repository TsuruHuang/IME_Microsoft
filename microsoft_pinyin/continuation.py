"""Rank continuation branches at the cursor using pre-sampling token probabilities."""
from dataclasses import dataclass
import math
import re
import unicodedata

HAN = r"\u3400-\u9fff"
CHINESE = re.compile(f"[{HAN}]+")
WORD = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:['’.-][A-Za-z0-9]+)*(?:\+\+|#)?")
INCOMPLETE = {"一个", "一场", "一次", "一些", "指定", "当前", "正在", "已经", "今天的", "相关", "更多"}


@dataclass(frozen=True)
class Suggestion:
    label: str
    insert: str
    kind: str
    prefix: str = ""
    probability: float | None = None


def decode_piece(item):
    try:
        return bytes(item["bytes"]).decode("utf-8")
    except (KeyError, ValueError, UnicodeError):
        return ""


def chinese_phrase(first, steps):
    if not CHINESE.fullmatch(first):
        return first
    result = first
    for step in steps[1:]:
        piece = decode_piece(step)
        if not CHINESE.fullmatch(piece) or piece.startswith(("吗","呢","的是","是多少","的。")) or len(result + piece) > 9:
            break
        # Expand leading function words and confident adjacent tokens; keep a
        # short self-contained unit when the next token is ambiguous.
        if len(result) >= 2 and result not in INCOMPLETE and step.get("logprob", -99) < -1.15:
            break
        result += piece
    return result


def token_branches(steps):
    """A separately sampled space has its own next-token distribution."""
    branches = []
    prefix, weight = "", 1.0
    for index, step in enumerate(steps):
        for item in step.get("top_logprobs", []):
            score = weight * math.exp(min(0, item["logprob"]))
            if not math.isfinite(score) or score < .002:
                continue
            sampled = item["id"] == step["id"]
            piece = decode_piece(item)
            end = index
            if not piece and sampled and item.get("bytes"):
                partial = bytes(item["bytes"])
                for end in range(index + 1, min(len(steps), index + 4)):
                    partial += bytes(steps[end].get("bytes", []))
                    try:
                        piece = partial.decode("utf-8")
                        break
                    except UnicodeDecodeError:
                        continue
            if piece.strip(" "):
                branches.append((score, prefix + piece, steps[end:] if sampled else ()))
        sampled_piece = decode_piece(step)
        if not sampled_piece or sampled_piece.strip(" "):
            break
        prefix += sampled_piece
        weight *= math.exp(min(0, step.get("logprob", -99)))
    return sorted(branches, key=lambda branch: branch[0], reverse=True)


def latin_word(piece, branch):
    """Join subwords only along the branch that the model actually generated."""
    word = piece
    for step in branch[1:]:
        extra = decode_piece(step)
        if not extra or not WORD.fullmatch(word + extra) or len(word + extra) > 40:
            break
        word += extra
    return word


def prediction_data(backend, prompt, right, cancelled, fast, infill):
    if infill and right.strip():
        try:
            data = backend.request("/infill", {"input_prefix":prompt, "input_suffix":right, "prompt":"",
                                   "n_predict":5, "n_probs":24, "post_sampling_probs":False,
                                   "cache_prompt":True, "temperature":0, "stream":False},
                                   timeout=15, cancelled=cancelled)
            if data.get("completion_probabilities"):
                return data
        except RuntimeError:
            pass  # Some custom GGUF models do not support infill.
    if not fast or right.strip():
        return backend.complete(prompt, cancelled=cancelled)
    data = backend.complete(prompt, 2, cancelled)
    steps = data.get("completion_probabilities", [])
    if len(steps)==2:
        sample=b"".join(bytes(step.get("bytes", [])) for step in steps)
        if re.fullmatch(rb" *[A-Za-z][A-Za-z0-9'.-]*", sample):
            return backend.complete(prompt, 5, cancelled)
    return data


def missing_before_right(word, right):
    """Remove a Han suffix already present at the literal caret boundary."""
    for length in range(min(len(word),len(right)),0,-1):
        suffix=word[-length:]
        if CHINESE.fullmatch(suffix) and right.startswith(suffix):
            return word[:-length]
    return word


def suggestions(backend, left, right, vocabulary, cancelled=None, punctuation=False, fast=False, infill=False):
    if not left.strip() or left.endswith(("\n", "\r")):
        return []
    prompt = left[-256:].rstrip(" \t")
    if not prompt:
        return []
    if re.search(r"[A-Za-z0-9_]$", left) and re.match(r"[A-Za-z0-9_]", right):
        return []
    data = prediction_data(backend, prompt, right, cancelled, fast, infill)
    steps = data.get("completion_probabilities", [])
    if not steps:
        return []
    results = []
    stem = re.search(r"[A-Za-z]+$", left)
    recent_words = re.findall(r"[a-z]+", prompt.lower())[-5:]
    marks = "，。！？：；、" if CHINESE.search(re.split(r"[。！？!?\n]",prompt[-64:])[-1]) else ",.!?:;"
    allow_mark = (punctuation and not left[-1].isspace() and
                  not unicodedata.category(left[-1]).startswith("P") and
                  not unicodedata.category((right.lstrip() or " ")[0]).startswith("P"))
    for prob, raw, branch in token_branches(steps):
        piece = raw.lstrip(" ")
        space = raw.startswith(" ") and not left[-1].isspace()
        if piece and piece in marks and len(piece)==1:
            if allow_mark:
                results.append(Suggestion(piece,piece,"标点",probability=prob))
                allow_mark=False
                if len(results)==9: break
            continue
        if WORD.fullmatch(piece):
            word = latin_word(piece, branch)
            if stem and not space:
                if (stem[0] + word).casefold() not in vocabulary:
                    continue
            elif left[-1].isspace() and not raw.startswith(" ") and re.search(r"[A-Za-z0-9]$", prompt):
                # The prompt omits typed whitespace. A suffix to its previous word cannot cross that boundary.
                continue
            elif (word.casefold() not in vocabulary and not word.isupper()
                  and not (word[0].isupper() and (len(word) >= 3 or branch))):
                continue
            if re.match(r"[A-Za-z0-9_]", right):
                continue
            if len(word) >= 3 and word.casefold() in recent_words:
                continue
        elif CHINESE.fullmatch(piece):
            word = chinese_phrase(piece, branch)
            if prompt.endswith(word):
                continue
            # A model can restart a Chinese word whose first character is
            # already at the caret. Insert only the missing suffix.
            for overlap in range(min(4, len(word)-1), 0, -1):
                if prompt.endswith(word[:overlap]):
                    word = word[overlap:]
                    break
        else:
            continue
        if right and right.lstrip().casefold().startswith(word.casefold()):
            continue
        word = missing_before_right(word,right)
        if any(s.label.casefold() == word.casefold() for s in results):
            continue
        results.append(Suggestion(word, (" " if space else "") + word, "AI", probability=prob))
        if len(results) == 9:
            break
    return results



GAP_PROMPT='You are a bilingual fill-in-the-blank solver. [MASK] marks a gap in ONE Chinese or English sentence. Read the entire sentence, especially the clues AFTER the gap. Return up to 3 different short words or noun phrases for the gap, best first, in the original language. If it is already complete and natural without adding anything, return an empty list. Never repeat the context. Example: 小鸟展开[MASK]飞上了天空。 -> {"words":["翅膀","双翼"]}. Example: She cut the bread with a [MASK]. -> {"words":["knife"]}.'


def manual_gap(backend,left,right,cancel,vocabulary=None,punctuation=False):
    """Use one request. A short Han suffix is often the rest of an unfinished word."""
    if vocabulary is not None and re.fullmatch(r"[\u3400-\u9fff]{1,4}[。！？.!?]?",right.strip()):
        return suggestions(backend,left,right,vocabulary,cancel,punctuation,fast=True,infill=True)
    from .proof_options import structured, schema_for
    if not left.strip() or not right.strip() or "[MASK]" in left+right:
        return []
    latin_end = re.search(r"[A-Za-z0-9_]$",left)
    latin_start = re.match(r"[A-Za-z0-9_]",right)
    if latin_end and latin_start:
        return []
    space=" " if left[-1].isascii() and left[-1].isalpha() else ""
    material=left+space+"[MASK]"+right
    raw=structured(backend,GAP_PROMPT,material,schema_for("words",{"type":"string"}),cancel,72)["words"]
    result=[]
    for value in raw[:3]:
        word=value.strip() if isinstance(value,str) else ""
        if (not re.fullmatch(r"[A-Za-z0-9+#. '’\-\u3400-\u9fff]{1,28}",word)
                or not any(c.isalnum() for c in word)
                or left.rstrip().casefold().endswith(word.casefold())
                or right.lstrip().casefold().startswith(word.casefold())):
            continue
        if CHINESE.fullmatch(word):
            for n in range(len(word)-1,0,-1):
                if left.endswith(word[:n]):
                    word=word[n:]
                    break
        word=missing_before_right(word,right)
        if not word or any(r.label.casefold()==word.casefold() for r in result):
            continue
        before=" " if latin_end and word[0].isascii() and word[0].isalnum() else ""
        after=" " if latin_start and word[-1].isascii() and word[-1].isalnum() else ""
        result.append(Suggestion(word,before+word+after,"AI"))
    return result
