"""Paired GPU0 run. Public lexicon, synthetic drafts, no user term history."""
from pathlib import Path
import json
import os
import sys
import threading
import time
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from hashlib import file_digest
from statistics import median
from math import ceil
from microsoft_pinyin.backend import Backend
from microsoft_pinyin.engine import Engine
from microsoft_pinyin.preferences import load
from microsoft_pinyin.model_download import DEFAULT_SHA256 as MODEL_HASH
from microsoft_pinyin.proof_options import probe, revised
from microsoft_pinyin.recent_proof import RecentReview
from microsoft_pinyin.continuation import manual_gap, suggestions
from microsoft_pinyin.iterative_review import IterativeReview, spelling_evidence


def timing(values):
    return [round(median(values),1),sorted(values)[ceil(.95*len(values))-1]]


def hit(row):
    return any(w.casefold()==ref.casefold() for w in row["pool"][:3] for ref in row["refs"])


def run(output):
    os.environ["GGML_VK_VISIBLE_DEVICES"]="0"
    model=Path(load()["model"])
    with model.open("rb") as stream:
        digest=file_digest(stream,"sha256").hexdigest()
    if digest!=MODEL_HASH:
        raise ValueError("需要基准 2B 模型")
    with patch("microsoft_pinyin.engine.profile_data",return_value=ROOT/"assets/english"):
        engine=Engine()
    fixtures=json.loads((ROOT/"tests/fixtures/reliability.json").read_text("utf8"))
    result=dict(device="Vulkan0",sha256=MODEL_HASH,prediction=[],proof=[],summary={})
    summary=result["summary"]
    cancel=threading.Event()
    backend=Backend(model,"Vulkan0").start()
    try:
        probe(backend,None)
        result["partial_word"]=[e.insert for e in manual_gap(backend,"我们使用机器","习模型。",cancel,engine.vocabulary)]
        print("partial_word",result["partial_word"])
        suggestions(backend,"下班后请去","拿包裹。",engine.vocabulary,fast=True,infill=True)
        for i,r in enumerate(fixtures["prediction"]):
            l,rhs=r["left"],r["right"]
            methods=["infill","gap"] if rhs else ["end"]
            for key in methods[::(-1 if i%2 else 1)]:
                start=time.perf_counter()
                local=engine.completion(l,rhs) if not rhs else None
                if key=="gap":
                    pool=manual_gap(backend,l,rhs,cancel,engine.vocabulary)
                else:
                    pool=[local] if local else suggestions(backend,l,rhs,engine.vocabulary,cancel,fast=True,infill=True)
                elapsed=round(1000*(time.perf_counter()-start),1)
                result["prediction"].append(dict(r,method=key,ms=elapsed,pool=[e.label for e in pool],
                                                  insert=[e.insert for e in pool]))
        for key in ("infill","gap","end"):
            rows=[r for r in result["prediction"] if r["method"]==key]
            pos=[r for r in rows if r["refs"]]
            neg=[r for r in rows if not r["refs"]]
            summary[key]=dict(n=len(pos),top3=sum(hit(r) for r in pos),
                              clean=len(neg),prompted=sum(bool(r["pool"]) for r in neg),
                              median_p95_ms=timing([r["ms"] for r in pos]))
        print(summary)
        output.write_text(json.dumps(result,ensure_ascii=False,indent=2),"utf8")
        for r in fixtures["proof"]:
            l=r["left"]
            start=time.perf_counter()
            review=RecentReview(backend,l,r["right"],len(l),None,"平衡",lambda _:False)
            runner=IterativeReview(review,"",engine.vocabulary,near_sound=True)
            for _ in range(3):
                runner.advance(cancel)
                if not runner.expand:break
            ms=round(1000*(time.perf_counter()-start),1)
            result["proof"].append(dict(r,ms=ms,raw=[revised(l,e) for e in runner.rows],
                strict=[revised(l,e) for e in runner.rows if spelling_evidence(e,engine.vocabulary)],
                filtered=[revised(l,e) for e in runner.visible_rows]))
            if len(result["proof"])%40==0:print(len(result["proof"]))
        rows=result["proof"]
        summary["proof"]=dict(n=len(rows),gold=sum(len(r["gold"]) for r in rows),
            clean=sum(not r["gold"] for r in rows),median_p95_ms=timing([r["ms"] for r in rows]))
        for key in ("raw","strict","filtered"):
            summary[key]=dict(hits=sum(len(set(r[key])&set(r["gold"])) for r in rows),
                              extra=sum(len(set(r[key])-set(r["gold"])) for r in rows),
                              prompted=sum(bool(r[key]) and not r["gold"] for r in rows))
        output.write_text(json.dumps(result,ensure_ascii=False,indent=2),"utf8")
        print(summary)
    finally:
        backend.close()


if __name__=="__main__":
    run(Path(sys.argv[1]))

