"""Rank localized edits using only the active backend. All offsets refer to the original draft."""
import json
import re

import jieba
from collections import Counter
from dataclasses import replace

from .homophones import ambiguous_words, grammar_slots, split_words, CLOZE, LITERAL
from .proofread import PROTECTED, check_text, completed_choice, generate, passage, proposal, sentence_choice

STRATEGIES = ("快速", "平衡", "充分复核")
INSTRUCTION = (
    "你在校对用户已经写好的中英文，不润色。返回最多三项独立、可信的局部纠错，按值得采用的顺序。"
    "输入通顺、语境不足或只有风格差异时返回空列表。不要凑数。每项只改一个位置。"
    "可以为同一错处给出不同合理写法；也可纠正不同位置。不要制造叠字或添无依据的字。"
    "from 必须是原句中的连续原文，to 为其替换，occurrence 是原文中该片段第几次出现（从1开始）。"
    "只纠正 draft。左右文和词典提示仅供参考。保留事实、专名、标点及语言。"
)
STRING = {"type": "string"}
EDIT = {"type":"object", "properties":{"from":STRING,"to":STRING,"occurrence":{"type":"integer","minimum":1}},
        "required":["from","to","occurrence"],"additionalProperties":False}


def structured(backend, instruction, material, schema, cancel, limit):
    response = backend.request("/v1/chat/completions", {
        "messages":[{"role":"system","content":instruction},{"role":"user","content":json.dumps(material,ensure_ascii=False)}],
        "temperature":0,"max_tokens":limit,"chat_template_kwargs":{"enable_thinking":False},
        "response_format":{"type":"json_schema","json_schema":{"name":"proof","strict":True,"schema":schema}},
    }, timeout=45, cancelled=cancel)
    choice = completed_choice(response)
    data = json.loads(choice["message"]["content"])
    name, = schema["required"]
    if not isinstance(data, dict) or not isinstance(data.get(name), list):
        raise ValueError("模型未返回可用的校对结果")
    return data


def schema_for(name, item):
    return {"type":"object","properties":{name:{"type":"array","items":item,"maxItems":3}},
            "required":[name],"additionalProperties":False}


def revised(draft, edit):
    suffix = edit.prefix + edit.trailing
    if not draft.endswith(suffix):
        raise ValueError("纠错原文位置已变化")
    return draft[:-len(suffix)] + edit.insert + edit.trailing


def lookup(draft, before, after, observed):
    if not re.search(r"[\u3400-\u9fff]",draft):
        return []
    protected = [m.span() for rule in (LITERAL,PROTECTED) for m in rule.finditer(draft)]
    words = [word[:3] for word in ambiguous_words(draft,before,after,observed)]
    candidates = words + split_words(draft,protected)
    for pos,options in grammar_slots(draft,after,protected):
        candidates.append((pos,options[0],options[1:]))
    # Spend the first slots on different words. Repeated occurrences still
    # compete independently when the three-site budget has room for them.
    sites = []
    seen_words = set()
    deferred = []
    for pos,word,options in candidates:
        if any(a < pos+len(word) and pos < b for a,b in protected):
            continue
        site = pos,word,options
        if word in seen_words:
            deferred.append(site)
        else:
            sites.append(site)
            seen_words.add(word)
    chosen = []
    for pos,word,options in sites + deferred:
        if any(a < pos+len(word) and pos < a+len(w) for a,w,_ in chosen):
            continue
        chosen.append((pos,word,options))
        if len(chosen)==3:
            break
    return chosen


def score_gain(backend, left, right, edit, cancel, cache):
    end = len(left)-len(edit.trailing)
    start = end-len(edit.prefix)
    prefix = left[max(0,start-64):start]
    suffix = (edit.trailing+right)[:12]
    def score(word):
        key = prefix,word+suffix
        if key not in cache:
            cache[key] = backend.continuation_score(*key,cancel)
        return cache[key]
    old,new = score(edit.prefix),score(edit.insert)
    return None if old is None or new is None else new-old


def option_labels(draft, edits):
    result=[]
    for edit in edits:
        if draft.count(edit.prefix)>1:
            end=len(draft)-len(edit.trailing)
            occurrence=draft[:end].count(edit.prefix)
            edit=replace(edit,label=f"{edit.label}（第{occurrence}处）")
        result.append(edit)
    return result


def proof_options(backend, left, right, cancel, observed=None, strategy="平衡", selection=False, protects=None, first_ready=None, target=None):
    draft = target if target is not None else left if selection else passage(left,right)
    if target is not None and not left.endswith(target):
        return []
    if not draft or strategy not in STRATEGIES or not getattr(backend,"proof_chat",True):
        return []
    before,after = left[:-len(draft)][-96:],right[:64]
    sites = lookup(draft,before,after,observed)
    anchor=None
    cache={}
    scoring=getattr(backend,"proof_score",True)
    if strategy!="快速" and scoring:
        anchor=check_text(backend,left,right,draft,900 if selection else 320,cancel,observed)
        if anchor and protects and protects(anchor): anchor=None
        if anchor and len(anchor.insert)>len(anchor.prefix):
            gain=score_gain(backend,left,right,anchor,cancel,cache)
            if gain is None or gain<=0: anchor=None
        if anchor and first_ready:
            first_ready(option_labels(draft,[anchor]))
    conservative = strategy=="平衡" and scoring and anchor is None
    if conservative and not sites:
        return []
    material={"draft":draft,"前文":before,"后文":after,
              "词典参考":[[w,*opts] for _,w,opts in sites]}
    if observed: material["本次拼音"]=observed
    raw={} if conservative else structured(backend, INSTRUCTION, material, schema_for("edits",EDIT),cancel,210)
    pool={}
    dictionary_edits={}
    if anchor: pool[revised(draft,anchor)]=(anchor,{"primary"})
    def add(start,old,new,source):
        if not old or not new or len(old)>32 or len(new)>32 or draft[start:start+len(old)]!=old:
            return
        edited=draft[:start]+new+draft[start+len(old):]
        edit=proposal(left,right,draft,edited)
        if edit and not (protects and protects(edit)):
            pool.setdefault(edited,(edit,set()))[1].add(source)
            if source in ("lexical","dictionary"):
                dictionary_edits[edit]=replace(edit,prefix=old,insert=new,trailing=draft[start+len(old):])
    for row in raw.get("edits",[]):
        old,new = row["from"],row["to"]
        at = row["occurrence"]
        if not old or not isinstance(at,int) or at<1: continue
        matches=list(re.finditer(re.escape(old),draft))
        if at<=len(matches): add(matches[at-1].start(),old,new,"model")
    if strategy=="快速":
        return option_labels(draft,[edit for edit,_ in pool.values()][:3])
    for pos,old,options in sites:
        for new in options:
            lexical = len(old)==len(new)==2
            add(pos,old,new,"lexical" if lexical else "dictionary")
    if not pool: return []
    # Bound by construction: one anchor, up to three model edits and three
    # alternatives at each of three sites. No late site's choices are sliced off.
    shortlisted=list(pool.values())
    if anchor and len(shortlisted)==1: return option_labels(draft,[anchor])
    def rank(order):
        choices=[]
        for i in order:
            edit=shortlisted[i][0]
            exact=dictionary_edits.get(edit,edit)
            if len(draft)*(1+len(order))<=700:
                choices.append({"id":i,"句子":revised(draft,edit)})
            else:
                choices.append({"id":i,"起点":len(draft)-len(exact.prefix+exact.trailing),
                                "原词":exact.prefix,"改为":exact.insert})
        material={"原句":draft,"前文":before,"后文":after,
                  "候选":choices}
        return structured(backend,
            "校对原句。选择确有依据且保留原意的局部修正，按推荐程度返回 id，可返回零到三项。"
            "句子已经正确请返回空数组。核对语法、动作方向、术语和上下文。多个互斥但合理的修正可并列。"
            "不要因某项是常用词就替换，不要推荐无依据的增字。",
            material,schema_for("ids",{"type":"integer","enum":list(order)}),cancel,48).get("ids",[])
    order=list(range(len(shortlisted)))
    ids=[] if conservative else list(dict.fromkeys(rank(order)))
    if strategy=="充分复核":
        reverse=list(dict.fromkeys(rank(order[::-1])))
        votes=Counter(ids+reverse)
        ids=list(dict.fromkeys(ids+reverse))
    else:
        votes=Counter(ids)
    ranked=[]
    # Also evaluate competing dictionary readings omitted by a list-position-
    # sensitive judge. Require positive contextual lift over their isolated
    # frequency advantage before showing a reading which no judge endorsed.
    lexical_ids=set()
    for index,(edit,sources) in enumerate(shortlisted):
        if "lexical" in sources:
            lexical_ids.add(index)
    if scoring:
        eligible=order if conservative else sorted(lexical_ids)
        ids.extend(i for i in eligible if i not in ids)
    for pos,i in enumerate(ids):
        if i not in order: continue
        edit,sources=shortlisted[i]
        if anchor and edit==anchor: continue
        exact=dictionary_edits.get(edit,edit)
        gain=None
        if scoring:
            gain=score_gain(backend,left,right,exact,cancel,cache)
        if scoring and (gain is None or gain<=0): continue
        if conservative or (i in lexical_ids and scoring and (not votes[i] or not anchor)):
            neutral=[]
            for word in (exact.prefix,exact.insert):
                key=("",word)
                if key not in cache: cache[key]=backend.continuation_score("",word,cancel)
                neutral.append(cache[key])
            if None in neutral: continue
            lift=gain-(neutral[1]-neutral[0])
            if lift<=0: continue
            if conservative:
                if gain<8 or lift<3: continue
                end=len(draft)-len(exact.trailing)
                start=end-len(exact.prefix)
                masked=before+draft[:start]+"____"+draft[end:]+after
                alternatives=(exact.prefix,exact.insert)
                supported=True
                for pair in (alternatives,alternatives[::-1]):
                    answer=generate(backend,CLOZE,masked+"\n备选词："+"、".join(pair),48,cancel)
                    if i in lexical_ids and answer==exact.insert:
                        supported=True
                        break
                    if answer!=exact.insert:
                        supported=False
                        if i not in lexical_ids: break
                if not supported: continue
                # Single characters and pairs reconstructed across a segmentation
                # boundary may look good in a blank while damaging a valid phrase.
                # Ask the model to compare both complete readings with the original visible.
                if len(exact.prefix)==1 or not jieba.get_FREQ(exact.prefix):
                    chosen=sentence_choice(backend,before+draft[:start],draft[end:]+after,list(alternatives),cancel)
                    if chosen!=exact.insert: continue
        if not conservative and not votes[i] and i not in lexical_ids: continue
        if strategy=="充分复核" and votes[i]==1 and (gain is None or gain<=0): continue
        priority=(gain,lift,votes[i],-pos) if conservative else (votes[i],gain is not None and gain>0,len(sources),-pos)
        ranked.append((priority,edit))
    ranked.sort(key=lambda entry:entry[0],reverse=True)
    ordered=([anchor] if anchor else [])+[edit for _,edit in ranked]
    # Compare the actual changed offsets, excluding the extra Han character
    # used to label a single-character edit. Offer another site before synonyms.
    accepted=[]
    alternatives=[]
    positions=set()
    for edit in ordered:
        start=len(left)-len(edit.trailing)-len(edit.prefix)
        offset=next((i for i,(a,b) in enumerate(zip(edit.prefix,edit.insert)) if a!=b),
                    min(len(edit.prefix),len(edit.insert)))
        site=dictionary_edits.get(edit)
        position=len(left)-len(site.trailing+site.prefix) if site else start+offset
        if position in positions:
            alternatives.append(edit)
        else:
            accepted.append(edit)
        positions.add(position)
    accepted.extend(alternatives)
    return option_labels(draft,accepted[:3])


def probe(backend,cancel):
    backend.proof_chat=False
    backend.proof_score=False
    try:
        result=structured(backend,"Return an empty list of ids.","probe",schema_for("ids",{"type":"integer"}),cancel,32)
        backend.proof_chat=isinstance(result.get("ids"),list)
        backend.proof_score=backend.continuation_score("一","二",cancel) is not None
    except (OSError,RuntimeError,ValueError,KeyError,IndexError):
        if cancel is not None and cancel.is_set(): raise InterruptedError("已取消加载")

