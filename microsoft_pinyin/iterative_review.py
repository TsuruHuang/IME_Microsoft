"""Incremental single-site suggestions, each independently applicable to the original left text."""
import re
from pypinyin import Style, lazy_pinyin, pinyin

from .proof_options import EDIT, schema_for, structured
from .proofread import proposal

DEFAULT_PROMPT = "校对当前左文。只提出一处有明确依据的错别字、拼写或语法错误；如果没有则返回空数组。保持文风与事实。"
ITERATIVE = "逐轮纠错"
FORMAT = "from 逐字引用，to 给出替换，occurrence 是该片段从左到右第几次出现。已经修改的位置保留，右文仅供参考。"

def near_syllable(a,b):
    # At most one common initial or final substitution, never arbitrary edits.
    return (any(a.endswith(x) and b==a[:-len(x)]+y
                for x,y in (("ang","an"),("eng","en"),("ing","in"))) or
            any(a.startswith(x) and b==y+a[len(x):]
                for x,y in (("zh","z"),("sh","s"),("ch","c"),("l","n"),("f","h"))))


def spelling_evidence(edit, vocabulary, *, near_sound=False):
    old,new = edit.prefix,edit.insert
    if re.fullmatch("[A-Za-z]+",old) and re.fullmatch("[A-Za-z]+",new):
        old,new = old.casefold(),new.casefold()
        if old in vocabulary or new not in vocabulary or abs(len(old)-len(new))>2:
            return False
        distances = list(range(len(new)+1))
        for i,previous_char in enumerate(old,1):
            previous,distances = distances,[i]
            for j,char in enumerate(new,1):
                distances.append(min(previous[j]+1,distances[-1]+1,previous[j-1]+(previous_char!=char)))
        return distances[-1]<=2
    while old and new and old[0]==new[0]:
        old,new=old[1:],new[1:]
    while old and new and old[-1]==new[-1]:
        old,new=old[:-1],new[:-1]
    if near_sound and len(old)==len(new)==1 and re.fullmatch("[\u3400-\u9fff]{2}",old+new):
        a,b=(pinyin(ch,style=Style.NORMAL,heteronym=True)[0] for ch in (old,new))
        return any(x==y or near_syllable(x,y) or near_syllable(y,x) for x in a for y in b)
    return bool(re.fullmatch("[\u3400-\u9fff]+",old) and re.fullmatch("[\u3400-\u9fff]+",new)
                and lazy_pinyin(old)==lazy_pinyin(new))


class IterativeReview:
    def __init__(self, review, prompt, vocabulary=None, *, near_sound=False):
        self.near_sound = near_sound
        self.review = review
        self.prompt = (prompt.strip() or DEFAULT_PROMPT) + FORMAT
        self.text = review.draft
        self.origin = list(range(len(self.text)))
        self.rows = []
        self.visible_rows = []
        self.vocabulary = vocabulary
        self.expand = False

    def advance(self, cancel):
        self.expand = False
        if not self.text or len(self.rows) >= 3:
            return self.visible_rows.copy()
        schema = schema_for("edits", EDIT)
        schema["properties"]["edits"]["maxItems"] = 1
        locks = "".join("1" if i is None else "0" for i in self.origin)
        material = {"左文": self.text, "右文": self.review.right[:64],
                    "已改位置": [m.span() for m in re.finditer("1+", locks)]}
        edits = structured(self.review.backend, self.prompt, material, schema, cancel, 96)["edits"]
        if edits and len(edits) == 1:
            self.add(edits[0])
        return self.visible_rows.copy()

    def add(self, item):
        old, new, occurrence = item["from"], item["to"], item["occurrence"]
        if not old or old == new or not isinstance(occurrence, int) or occurrence < 1:
            return
        matches = list(re.finditer(re.escape(old), self.text))
        if occurrence > len(matches):
            return
        a, b = matches[occurrence-1].span()
        draft = self.text[:a] + new + self.text[b:]
        current = proposal(self.text, self.review.right, self.text, draft)
        if not current:
            return
        # Map the actual difference, then build the human-readable label against
        # the original. Its extra neighbouring characters belong to neither lock.
        while old and new and old[0] == new[0]:
            old,new,a = old[1:],new[1:],a+1
        while old and new and old[-1] == new[-1]:
            old,new,b = old[:-1],new[:-1],b-1
        source = self.origin[a:b]
        original = self.review.draft
        if source:
            if None in source or source != list(range(source[0],source[-1]+1)):
                return
            start = source[0]
        else:
            previous = self.origin[a-1] if a else -1
            following = self.origin[b] if b<len(self.origin) else len(original)
            if previous is None or following != previous + 1:
                return
            start = following
        independent = original[:start]+new+original[start+len(old):]
        edit = proposal(original,self.review.right,original,independent)
        if not edit or not self.review.allowed(edit):
            return
        self.rows.append(edit)
        if self.vocabulary is None or spelling_evidence(edit,self.vocabulary,near_sound=self.near_sound):
            self.visible_rows.append(edit)
        self.origin[a:b] = [None]*len(new)
        self.text = draft
        self.expand = len(self.rows) < 3

    further = advance
