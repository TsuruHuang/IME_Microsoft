"""Two cancellable stages of automatic proofreading for one committed edit."""
import re
from dataclasses import replace

from .homophones import CLOZE, LITERAL, ambiguous_words
from .proof_options import lookup, option_labels, proof_options, revised, score_gain
from .proofread import PROTECTED, check_text, generate, passage, proposal, sentence_choice


DWELL_SECONDS = .8


def automatic_passage(left, right):
    draft = passage(left, right)
    if not draft and len(left) > 160:
        draft = passage(left[-160:], right)
    return draft if draft and left.endswith(draft) else ""


def inserted_length(previous, current):
    """Called only after the desktop has recognized an insertion at this caret."""
    if current.startswith(previous):
        return len(current) - len(previous)
    if len(current) >= 256:
        overlap = next((n for n in range(min(len(previous), len(current)-1), 7, -1)
                        if current.startswith(previous[-n:])), 0)
        if overlap:
            return len(current) - overlap
    common = 0
    for a, b in zip(previous, current):
        if a != b:
            break
        common += 1
    return len(current) - common


def recent_suffix(draft, added):
    # Include words committed just before this change. Bound long insertions too.
    start = max(0, len(draft) - min(14, max(1, added) + 6))
    while start and start < len(draft) and re.match("[a-zA-Z'’]", draft[start-1]) and re.match("[a-zA-Z'’]", draft[start]):
        start -= 1
    return draft[start:]


class CachedScores:
    """Scores belong to this edit and this active model only."""
    def __init__(self, backend):
        self.backend = backend
        self.scores = {}

    def __getattr__(self, name):
        return getattr(self.backend, name)

    def continuation_score(self, prefix, text, cancel):
        if cancel is not None and cancel.is_set():
            raise InterruptedError("上下文已改变")
        key = prefix, text
        if key not in self.scores:
            self.scores[key] = self.backend.continuation_score(prefix, text, cancel)
        return self.scores[key]


class RecentReview:
    def __init__(self, backend, left, right, added, observed, strategy, protects, *, selection=False):
        self.backend = CachedScores(backend)
        self.left, self.right = left, right
        self.draft = left if selection else automatic_passage(left, right)
        self.recent = recent_suffix(self.draft, added)
        self.observed, self.strategy = observed, strategy
        self.protects = protects
        self.context_votes = {}
        self.first_rows = []
        self.buffered = []
        self.expand = False

    def allowed(self, edit):
        if not edit or self.protects(edit):
            return False
        end = len(self.left) - len(edit.trailing)
        start = end - len(edit.prefix)
        return not any(m.start() < end and start < m.end() for rule in (LITERAL, PROTECTED)
                       for m in rule.finditer(self.left + self.right))

    def nearby_words(self):
        before = self.left[:-len(self.draft)][-96:]
        words = ambiguous_words(self.draft, before, self.right[:64], self.observed, common_verbs=True)
        start = len(self.draft) - len(self.recent)
        sites = sorted((site[:3] for site in words if site[0] >= start and len(site[1]) == 2),
                       key=lambda site: site[0], reverse=True)
        if not sites:
            return []
        # Try the nearest occurrence first. A valid use there should not hide
        # the same spelling just before it in this edit.
        return [site for site in sites if site[1] == sites[0][1]][:3]

    def repeated_in_clause(self, pos, word):
        before = re.split(r"[，,。；;！？!?]", self.draft[:pos])[-1]
        after = re.split(r"[，,。；;！？!?]", self.draft[pos+len(word):], maxsplit=1)[0]
        return word in before or word in after

    def context_supports(self, edit, cancel):
        # Recheck ambiguous edits at a split caret or at a repeated source.
        # Compare complete readings, with the original explicitly available.
        position = len(self.draft) - len(edit.trailing) - len(edit.prefix)
        if not self.right.strip().strip(" ，。！？,.!?") and not self.repeated_in_clause(position, edit.prefix):
            return True
        key = revised(self.left, edit)
        if key not in self.context_votes:
            start = len(self.left) - len(edit.trailing) - len(edit.prefix)
            before = self.left[max(0, start-96):start]
            after = (edit.trailing + self.right)[:96]
            answer = sentence_choice(self.backend, before, after, [edit.prefix, edit.insert], cancel)
            self.context_votes[key] = answer == edit.insert
        return self.context_votes[key]

    def verify_word(self, site, cancel):
        pos, old, options = site
        end = pos + len(old)
        best = []
        cache = {}
        repeated = self.repeated_in_clause(pos, old)
        for new in dict.fromkeys(options):
            edit = proposal(self.left, self.right, self.draft, self.draft[:pos] + new + self.draft[end:])
            if not self.allowed(edit):
                continue
            exact = replace(edit, prefix=old, insert=new, trailing=self.draft[end:])
            gain = score_gain(self.backend, self.left, self.right, exact, cancel, cache)
            if gain is not None and (gain >= 8 or repeated and gain > 0):
                best.append((gain, edit, new))
        masked = self.left[:-len(self.draft)][-96:] + self.draft[:pos] + "____" + self.draft[end:] + self.right[:64]
        if repeated and best:
            before = self.left[:-len(self.draft)] + self.draft[:pos]
            after = self.draft[end:] + self.right
            choices = [old, *dict.fromkeys(options)]
            selected = generate(self.backend, "按具体语境为标记位置选词，关注紧邻的搭配、动作主体和宾语。"
                                "前后其他位置保持原样。只填该处最合适的词。",
                                {"前文":before[-96:], "后文":after[:96], "选项":choices}, 48, cancel, choices=choices)
            for _, edit, word in best:
                if word == selected and self.context_supports(edit, cancel):
                    return edit
            # A multi-way vote can favour a different synonym. Independently
            # compare high-gain readings with the original sentence below.
        for gain, edit, new in sorted(best, key=lambda row: row[0], reverse=True):
            if gain < 8:
                continue
            neutral = [self.backend.continuation_score("", word, cancel) for word in (old, new)]
            if None in neutral or gain - (neutral[1] - neutral[0]) < 3:
                continue
            for pair in ((old, new), (new, old)):
                if generate(self.backend, CLOZE, masked + "\n备选词：" + "、".join(pair), 48, cancel) == new:
                    if self.context_supports(edit, cancel):
                        return edit
                    break
        return None

    def initial(self, cancel):
        if not self.recent or not self.backend.proof_chat:
            return []
        whole = self.recent == self.draft
        if self.strategy == "快速" or not self.backend.proof_score:
            # Keeping left intact lets the selected text use preceding words as context.
            # A structured response can already contain further options at no extra cost.
            rows = proof_options(self.backend, self.left, self.right, cancel, self.observed,
                                 self.strategy, protects=self.protects, target=self.recent)
            rows = [r for r in rows if self.allowed(r)]
            self.buffered = rows[1:]
            self.expand = bool(self.buffered) or not whole
        else:
            sites = self.nearby_words()
            if sites:
                edit = next((edit for site in sites if (edit := self.verify_word(site, cancel))), None)
            else:
                edit = check_text(self.backend, self.left, self.right, self.recent, 320, cancel, self.observed)
                if self.allowed(edit) and len(edit.insert) > len(edit.prefix):
                    gain = score_gain(self.backend, self.left, self.right, edit, cancel, {})
                    if gain is None or gain <= 0:
                        edit = None
            rows = [edit] if self.allowed(edit) and self.context_supports(edit, cancel) else []
            self.expand = bool(rows or sites or not whole or self.strategy == "充分复核" or
                               lookup(self.draft, self.left[:-len(self.draft)][-96:], self.right[:64], self.observed))
        self.first_rows = option_labels(self.draft, [replace(r, label=f"纠错  {r.prefix} → {r.insert}") for r in rows[:1]])
        return self.first_rows

    def further(self, cancel):
        rows = list(self.first_rows)
        seen = {revised(self.left, row) for row in rows}
        def append(options):
            for row in options:
                result = revised(self.left, row)
                if (len(rows) < 3 and result not in seen and self.allowed(row)
                        and (self.strategy == "快速" or not self.backend.proof_score or self.context_supports(row, cancel))):
                    rows.append(row)
                    seen.add(result)
        append(self.buffered)
        if len(rows) < 3 and not (self.recent == self.draft and
                                  (self.strategy == "快速" or not self.backend.proof_score)):
            append(proof_options(self.backend, self.left, self.right, cancel, self.observed,
                                 self.strategy, protects=self.protects, target=self.draft))
        return rows
