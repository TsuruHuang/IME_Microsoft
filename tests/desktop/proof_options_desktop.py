"""Actual key and pointer routing in dedicated Chrome and verified empty Codex editors.
Controlled rows isolate UI behavior from model accuracy. Live rows use the normal model pipeline.
Only synthetic, allowlisted strings can enter a trace.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import threading
import uuid
from itertools import product
import win32api as api
import win32con as k
import win32gui as gui

ROOT=Path(__file__).resolve().parents[2]
TEST_DWELL_MS=int(os.environ.get("IME_TEST_PROOF_DWELL_MS","800"))
TIMING_MATRIX=os.environ.get("IME_TEST_TIMING_MATRIX")=="1"
TIMER_KEYS=("delay_ms","proof_delay_ms","proof_dwell_ms")
sys.path.insert(0,str(ROOT))
from desktop_smoke import wait
from microsoft_pinyin.desktop import send
from microsoft_pinyin.proof_options import revised
from microsoft_pinyin.proofread import Correction

def scenarios():
    # Fourteen controlled edits exercise actual key dispatch, selection and location.
    cases=[]
    for i,topic in enumerate("备份 扫描 升级 入库 提货 排练 油压 加工 运输 交货 收款 清点 封存 转交".split()):
        source=f"关于{topic}，甲项先登记，甲项后复核。"
        cases.append(dict(left=source,kind="controlled",rank=i%3,action=("stale" if i in (9,10) else "mouse" if i%2 else "key")))
    data=json.loads((ROOT/"tests/fixtures/proof_options_cases.json").read_text("utf8"))
    # Spread types and topics over the development and blind sets; no output-based selection.
    for j,family in enumerate((1,3,6,9,11,14,16,17,18,19,20,21,22,25,29,33,37,40,45,47,50,51,52,53,55,59)):
        row=[r for r in data if r["family"]==family][(0,1,9,2)[j%4]]
        cases.append(dict(left=row["left"],kind="model",rank=j%3,action="mouse" if j%2 else "key",expected=row["expected"]))
    for left,rank in (("电脑一直提示磁盘空间不足。请更换银盘阵列。",1),
                      ("电脑上的银盘阵列",2),
                      ("Please chek the adress before sending.",1)):
        cases.append(dict(left=left,kind="model",rank=rank,action="mouse"))
    sentence="电脑的银盘阵列 这句话还是不会触发制动修改机制，这个制动也是。"
    for text,target,rank in (
            ("电脑的银盘阵列","电脑的硬盘阵列",0),
            ("这句话还是不会触发制动修改机制","这句话还是不会触发自动修改机制",0),
            (sentence,sentence.replace("制动","自动",1),1),
            ("这只银盘边上有一道划痕。",None,0),
            ("这台车的制动距离很短。",None,0)):
        cases.append(dict(left=text,kind="model",rank=rank,action="mouse" if rank else "key",required=target,
                          find_target=text==sentence))
    for source, action in (("电脑的银盘阵列。","key"),("请检查电脑的银盘阵列。","stale")):
        cases.append(dict(left=source,kind="model",rank=0,action=action,immediate=True,
                          required=source.replace("银盘","硬盘")))
    for stem, right in (("电脑配置清单里写着电脑的银盘",""),("配置清单已经写明需要更换电脑的银盘","，其余设备继续使用。")):
        left=stem+"阵列"
        cases.append(dict(left=left,stem=stem,right=right,kind="model",rank=0,action="key",
                          immediate=True,required=left.replace("银盘","硬盘")))
    if TIMING_MATRIX:
        timings=list(product((100,0),(200,0),(800,0)))
        fixed=[dict(cases[i],timers=t,rank=1,action="mouse") for i,t in enumerate(timings)]
        live=[dict(cases[i],timers=t) for i,t in zip((43,44,48,49,50,51,46,45),timings)]
        cases=[*fixed,dict(cases[8],timers=(100,0,800),rank=0,action="mouse",hold_for_expansion=True,immediate=True),
               dict(cases[11],timers=(0,0,0),rank=1,action="mouse",drag_between=True),*live,
               dict(cases[47],timers=(0,0,0)),
               dict(left="请先检查磁盘空间，再启用自动更新。",kind="model",rank=0,action="key",
                    required=None,timers=(0,0,0),no_predictions=True),
               dict(left="请把会议纪要发送给",kind="controlled-empty",rank=0,action="key",
                    required=None,timers=(500,0,0),late_words=True)]
        for case in cases:
            if "required" in case and case["required"] is None:
                case["display"]=dict(proof_auto_hide=True,proof_hide_seconds=2)
    if os.environ.get("IME_TEST_REVIEW_FEEDBACK")=="1":
        cases = [
            dict(left="车辆制动后制动保存", stem="车辆制动后制动", required="车辆制动后自动保存",
                 kind="model",rank=0,action="key",immediate=True,undo="apply"),
            dict(left="系统制动保存车辆制动记录", required="系统自动保存车辆制动记录",
                 kind="model",rank=0,action="mouse",immediate=True,undo="expire"),
            dict(left="收件人会受到系统发出的通知", required="收件人会收到系统发出的通知",
                 kind="model",rank=0,action="key",immediate=True),
            dict(left="这台车的制动机制",stem="这台车的制动",right="正常。",required=None,kind="model",rank=0,action="key"),
            dict(left=sentence, required=sentence.replace("制动","自动",1),kind="model",rank=0,action="key",find_target=True),
            dict(left="核对这个应用的纠错开关",kind="policy",rank=0,action="policy",block="no_proof_apps"),
            dict(left="核对这个应用的续词开关",kind="policy",rank=0,action="policy",block="no_prediction_apps"),
            dict(left="A nice day.",kind="cutoff",rank=0,action="notice"),
            dict(left="模拟拒写，甲项先登记，甲项后复核。",kind="controlled",rank=0,action="refuse",immediate=True),
        ]
    subset=os.environ.get("IME_DESKTOP_CASES","")
    if subset:
        indices=[int(n) for n in subset.split(",")]
        cases=[cases[n] for n in indices]
    if TIMING_MATRIX and os.environ.get("IME_TEST_COMPARE_TIMERS"):
        compare=tuple(map(int,os.environ["IME_TEST_COMPARE_TIMERS"].split(",")))
        if len(compare)!=3 or not all(0<=n<=5000 for n in compare):
            raise ValueError("Expected three waits in 0..5000 ms")
        cases=[dict(c,timers=compare) if c.get("find_target") else c for c in cases]
    if os.environ.get("IME_TEST_SPLIT_LONG")=="1":
        cases=[dict(c,stem=c["left"][:len(c["left"])//2]) if c.get("find_target") else c for c in cases]
    if os.environ.get("IME_TEST_ACCEPT_FIRST_SITE")=="1":
        cases=[dict(c,rank=0) if c.get("find_target") else c for c in cases]
    return cases


_trace_lock=threading.Lock()

def append(path,row):
    with _trace_lock, path.open("a",encoding="utf8") as stream:
        stream.write(json.dumps(row,ensure_ascii=False)+"\n")


def launch(pid,mode):
    trace=ROOT/".cache"/f"proof-ui-{mode}-{uuid.uuid4().hex}.jsonl"
    proc=subprocess.Popen([sys.executable,str(Path(__file__).resolve()),"--target",str(pid),str(trace)],cwd=ROOT)
    return proc,trace


def companion(pid,trace):
    from microsoft_pinyin import __main__ as main
    from microsoft_pinyin.panel import item_key
    cases={c["left"]:c for c in scenarios()}
    class Measured(main.RecentReview):
        def initial(self,cancel):
            case=cases.get(self.left)
            if not case: return []
            if case["kind"] == "cutoff":
                from unittest.mock import patch
                with patch.object(self.backend, "request", return_value={"choices":[{"finish_reason":"length"}]}):
                    return super().initial(cancel)
            if case["kind"]=="controlled-empty": return []
            if case["kind"]=="controlled":
                parts=self.left.split("甲项")
                self.controlled=[Correction("纠错  甲项 → "+word+("（第2处）" if index else "（第1处）"),
                    word,"纠错",prefix="甲项",trailing=(parts[-1] if index else parts[1]+"甲项"+parts[2]))
                    for word,index in (("乙项",0),("丙项",0),("丁项",1))]
                self.expand=True
                return self.controlled[:1]
            if (case.get("find_target") and not self.right.rstrip("\r\n") and not self.observed
                    and os.environ.get("IME_TEST_TRACE_REVIEW")=="1"):
                backend=self.backend.backend
                request=backend.request
                trail=[]
                owner=threading.get_ident()
                def traced(endpoint,data=None,**kwargs):
                    response=request(endpoint,data,**kwargs)
                    if threading.get_ident()!=owner or kwargs.get("cancelled") is not cancel:
                        return response
                    if endpoint=="/completion":
                        trail.append(dict(path=endpoint,prompt=data["prompt"],target=data.get("grammar"),
                            content=response.get("content"),cached=response.get("tokens_cached"),
                            tokens=[(r.get("id"),r.get("token"),r.get("logprob")) for r in response.get("completion_probabilities",[])]))
                    elif endpoint=="/v1/chat/completions":
                        choice=response["choices"][0]
                        trail.append(dict(path=endpoint,question=data["messages"][-1]["content"],answer=choice["message"]["content"],stop=choice["finish_reason"]))
                    return response
                from unittest.mock import patch
                with patch.object(backend,"request",traced):
                    rows=super().initial(cancel)
                append(trace,dict(left=self.left,event="model-trace",trail=trail,
                                  scores=[[p,t,v] for (p,t),v in self.backend.scores.items()]))
            else:
                rows=super().initial(cancel)
            if TIMING_MATRIX and not cancel.is_set():
                append(trace,dict(event="initial",left=self.left,recent=self.recent,strategy=self.strategy,
                                  can_score=self.backend.proof_score,sites=self.nearby_words(),right=self.right,
                                  output=[revised(self.left,r) for r in rows]))
            return rows
        def further(self,cancel):
            append(trace,dict(event="expand",left=self.left,when=time.perf_counter()))
            rows=self.controlled if hasattr(self,"controlled") else super().further(cancel)
            if not cancel.is_set():
                append(trace,dict(event="complete",left=self.left,when=time.perf_counter(),output=[revised(self.left,r) for r in rows]))
            return rows
    main.RecentReview=Measured
    initial=main.initial_review
    def measured_initial(review,vocabulary,cancel):
        rows=initial(review,vocabulary,cancel)
        if review.left in cases and not review.expand and not cancel.is_set():
            append(trace,dict(event="complete",left=review.left,when=time.perf_counter(),output=[revised(review.left,r) for r in rows]))
        return rows
    main.initial_review=measured_initial
    class Instrumented(main.Companion):
        ready=False
        def remember_undo(self,state,edit):
            super().remember_undo(state,edit)
            if self.undo:
                original=state.left[:-len(edit.insert+edit.trailing)]+edit.prefix+edit.trailing
                if cases.get(original,{}).get("undo"):
                    self.undo_case=original
                    append(trace,dict(event="undo-ready",left=original))
        def clear_undo(self):
            source=getattr(self,"undo_case",None)
            super().clear_undo()
            if source:
                self.undo_case=None
                append(trace,dict(event="undo-expired",left=source))
        def schedule(self,now,added=None):
            case=cases.get(self.last.left) if self.last else None
            if case and "timers" in case:
                self.settings.update(zip(TIMER_KEYS,case["timers"]))
                self.settings["keys"] = [""]*9 if case.get("no_predictions") else self.test_keys
                self.settings.update(proof_auto_hide=False,prediction_auto_hide=False)
                self.settings.update(case.get("display",{}))
            if os.environ.get("IME_TEST_REVIEW_FEEDBACK")=="1" and self.last:
                name = main.executable_name(pid)
                for flag in main.preferences.APP_LISTS:
                    self.settings[flag] = [name] if case and case.get("block")==flag else []
                self.app_identity = None
                self.update_app(self.last)
            super().schedule(now,added)
            if case and case.get("block"):
                append(trace,dict(left=self.last.left,event="policy",exe=name,prediction=not self.handled,proof=bool(self.check_at)))
        def render_candidates(self,state):
            super().render_candidates(state)
            if TIMING_MATRIX and state.left in cases and self.visible:
                x,y=gui.ClientToScreen(self.window,(0,0))
                boxes={json.dumps(item_key(r),ensure_ascii=False):[x+a,y+t,x+b,y+t+self.panel.row_height]
                       for r,(a,b,t,*_) in zip(self.visible[1],self.panel.cells)}
                entry=dict(event="layout",when=time.perf_counter(),left=state.left,caret=state.rect,boxes=boxes,
                           timers=[self.settings[k] for k in TIMER_KEYS],notice=self.panel.notice)
                if "display" in cases[state.left]:
                    entry["hotkeys"]=sorted(self.bindings)
                if self.panel.notice:
                    a,t,b,u=self.panel.notice_rect
                    entry.update(point=[x+(a+b)//2,y+(t+u)//2],origin=[x+a,y+t],hit=self.panel.hit((a+b)//2,(t+u)//2),
                                 binding_count=len(self.bindings),correct_key=any(main.CORRECT_ID<=i<main.CORRECT_ID+3 for i in self.bindings))
                append(trace,entry)
        def message(self,h,msg,w,l):
            if msg==k.WM_LBUTTONUP and self.visible and getattr(self.visible[0],"left",None) in cases:
                point=(l&0xffff,(l>>16)&0xffff)
                append(trace,dict(event="pointer",left=self.visible[0].left,point=point,index=self.panel.hit(*point)))
            return super().message(h,msg,w,l)
        def tick(self):
            prior=self.last
            super().tick()
            if self.last and self.last.left+self.last.right in cases:
                current=(self.last.left+self.last.right,len(self.last.left),len(self.last.right),
                         self.last.tail_distance,self.generation,bool(self.check_at),self.native_open)
                if current!=getattr(self,"observed_test_state",None):
                    self.observed_test_state=current
                    append(trace,dict(event="state",left=current[0],position=current[1:],
                         previous=None if not prior else [len(prior.left),len(prior.right),prior.tail_distance,
                             prior.control==self.last.control, self.last.left.startswith(prior.left),
                             prior.left+prior.right==current[0]],pending=bool(self.unsettled_insert)))
            if self.last and not self.last.left and not self.last.right:
                now=time.perf_counter()
                if not getattr(self,"empty",False) or (TIMING_MATRIX and now-getattr(self,"empty_at",0)>.15):
                    append(trace,dict(event="empty",left="",when=now))
                    self.empty_at=now
                self.empty=True
            else: self.empty=False
            if not self.ready and self.backend and self.last is not None:
                append(trace,dict(event="ready",left="",model=self.backend.model.name))
                self.ready=True
        def show(self,state,rows):
            super().show(state,rows)
            if self.visible and state.left in cases:
                bounds=[(a,b,y) for a,b,y,*_ in self.panel.cells]
                edits=[(i,r) for i,r in enumerate(self.visible[1]) if isinstance(r,Correction)]
                if edits:
                    origin_x,origin_y=gui.ClientToScreen(self.window,(0,0))
                    append(trace,dict(event="visible",when=time.perf_counter(),left=state.left,options=[revised(state.left,r) for _,r in edits],
                        screen_rects=[[origin_x+bounds[i][0],origin_y+bounds[i][2],origin_x+bounds[i][1],
                                       origin_y+bounds[i][2]+self.panel.row_height] for i,_ in edits],
                        points=[[(bounds[i][0]+bounds[i][1])//2,bounds[i][2]+self.panel.row_height//2] for i,_ in edits]))
        def finish_settings(self,requested):
            self.test_keys=list(requested["keys"])
            super().finish_settings(dict(requested,other_correct_keys=["Ctrl+Shift+F9","Ctrl+Shift+F10"],learn_terms=False,
                                         proof_dwell_ms=TEST_DWELL_MS))
            self.settings["learn_terms"]=False
    # Match the DPI context used by the production launcher.
    import ctypes
    main.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    app=Instrumented(pid)
    original_replace=app.desktop.replace_prefix
    def record_replace(old,prefix,replacement,trailing=""):
        tracked=hasattr(old,"left") and old.left in cases
        if tracked and cases[old.left]["action"] == "refuse":
            append(trace,dict(event="refused",left=old.left))
            return False
        if tracked:
            snapshot=app.desktop.snapshot()
            state=dict(equal=snapshot==old,same_content=main.content(snapshot)==main.content(old))
        reason=[]
        def tracing(frame,event,arg):
            if frame.f_code is original_replace.__func__.__code__:
                if event=="return" and not arg: reason.append(frame.f_lineno)
                return tracing
            return None
        if tracked: sys.settrace(tracing)
        try: ok=original_replace(old,prefix,replacement,trailing)
        finally:
            if tracked: sys.settrace(None)
        if tracked: append(trace,dict(event="replace",left=old.left,ok=ok,exit_line=reason,**state))
        return ok
    app.desktop.replace_prefix=record_replace
    app.run()


def events(path,text):
    if not path.exists(): return []
    lines=path.read_bytes().split(b"\n")[:-1]
    result=[]
    for line in lines:
        try: item=json.loads(line)
        except ValueError: continue
        if item["left"]==text: result.append(item)
    return result


def center(rect):
    return (rect[0]+rect[2])//2,(rect[1]+rect[3])//2


def covers(rect,point):
    return rect[0]<=point[0]<rect[2] and rect[1]<=point[1]<rect[3]


def probe_app(mode,window,strip,field,desk,focused,value,equal,clear,key,expected,initial,trace):
    from microsoft_pinyin.preferences import load,parse_key
    records=[]
    keys=[load()["correct_key"],"Ctrl+Shift+F9","Ctrl+Shift+F10"]
    warm="请把会议纪要发给"
    wait(lambda:any(e["event"]=="ready" for e in events(trace,"")),"model loaded and baseline observed",60)
    expected.add(warm)
    assert focused() and value() in ("",initial) and send(window,warm)
    equal(warm)
    wait(lambda:gui.IsWindowVisible(strip),"warm model",35)
    clear(warm)
    for c in scenarios():
        source=c["left"]
        assert focused() and value() in ("",initial)
        if TIMING_MATRIX:
            start=time.perf_counter()
            wait(lambda:any(e["event"]=="empty" and e["when"]>=start for e in events(trace,"")),
                 "companion sampled the empty test editor",5)
        right=c.get("right","")
        if "stem" in c:
            stem=c["stem"]
            expected.add(stem+right)
            assert send(window,stem+right)
            equal(stem+right)
            for _ in right:
                key(k.VK_LEFT)
            def positioned():
                caret=desk.snapshot()
                return caret and caret.left==stem and caret.right.rstrip("\r\n")==right
            wait(positioned,"verified insertion point")
            time.sleep(.20)  # Let the companion sample the first commit.
        expected.add(source+right)
        t=time.perf_counter()
        assert send(window,source[len(c.get("stem","")):])
        equal(source+right)
        record=dict(c)
        dwell=c.get("timers",(None,None,TEST_DWELL_MS))[2]
        try:
            if c["action"] == "policy":
                event = wait(lambda:next((e for e in events(trace,source) if e["event"]=="policy"),None),"app policy",5)
                assert event["prediction"] == (c["block"]!="no_prediction_apps")
                assert event["proof"] == (c["block"]!="no_proof_apps")
                assert value()==source
                records.append(dict(c,**{k:event[k] for k in ("exe","prediction","proof")},readback=value()))
                clear(source)
                continue
            if c["action"] == "notice":
                wait(lambda:"模型输出达到长度上限" in gui.GetWindowText(strip) and gui.IsWindowVisible(strip),
                     "truncated model notice",15)
                assert focused() and value()==source
                records.append(dict(c,notice="模型输出达到长度上限",readback=value()))
                clear(source)
                continue
            if c.get("immediate"):
                first=wait(lambda:next((r for r in events(trace,source) if r["event"]=="visible"),None),"first visible",15)
                done={"output":first["options"]}
            else:
                done=wait(lambda:next((r for r in events(trace,source) if r["event"]=="complete"),None),"proof scheduled",25)
            if c.get("find_target"):
                targets={c["required"],source.replace("银盘","硬盘")}
                assert set(done["output"][:2])==targets, f"Expected both target edits, received {len(done['output'])} options"
                c=dict(c,required=done["output"][c["rank"]])
                record.update(required=c["required"])
            record.update(output=done["output"],ms=round((time.perf_counter()-t)*1000))
            if "when" in done:
                record["finished_ms"]=round(1000*(done["when"]-t))
            if "required" in c:
                if c["required"] is None: assert not done["output"],"unexpected suggestion for valid text"
                else: assert len(done["output"])>c["rank"] and done["output"][c["rank"]]==c["required"],"target edit not at expected position"
            if done["output"]:
                visible=wait(lambda:next((r for r in reversed(events(trace,source)) if r["event"]=="visible" and r["options"]==done["output"]),None),"panel rows",3)
                history=[e for e in events(trace,source) if e["event"]=="visible"]
                assert all(e["options"][0]==visible["options"][0] for e in history)
                record["first_ms"]=round((history[0]["when"]-t)*1000)
                expansion=next((e for e in events(trace,source) if e["event"]=="expand"),None)
                if expansion and history[0]["when"] < expansion["when"]:
                    record["dwell_ms"]=round(1000*(expansion["when"]-history[0]["when"]))
                    record["configured_dwell_ms"]=dwell
                    assert record["dwell_ms"]>=dwell-10
                record["ms"]=round((visible["when"]-t)*1000)
                slot=min(c["rank"],len(visible["options"])-1)
                target=visible["options"][slot]+right
                assert focused() and value()==source+right and gui.IsWindowVisible(strip)
                expected.add(target)
                if c["action"]=="stale":
                    key(k.VK_LEFT)
                    wait(lambda:not gui.IsWindowVisible(strip),"stale correction dismissed")
                    assert value()==source+right
                    record["stale_cleared"]=True
                else:
                    if c["action"]=="mouse":
                        point=center(visible["screen_rects"][slot])
                        assert gui.WindowFromPoint(point)==strip, "Published correction point is outside the popup"
                        cursor=gui.GetCursorPos()
                        try:
                            api.SetCursorPos(point)
                            # Leave time for late continuations to arrive while a reader is aiming.
                            time.sleep(.35)
                            assert focused() and value()==source+right, "Editor changed while aiming at the correction"
                            assert gui.WindowFromPoint(point)==strip, "Popup moved away from the intended screen point"
                            latest=next(e for e in reversed(events(trace,source)) if e["event"]=="visible")
                            intended=visible["options"][slot]
                            record["pointer_still_on_target"] = (intended in latest["options"] and
                                covers(latest["screen_rects"][latest["options"].index(intended)],point))
                            if not record["pointer_still_on_target"]:
                                raise AssertionError("Correction moved away from the intended screen point before mouse-down")
                            if c.get("drag_between"):
                                api.SetCursorPos(center(latest["screen_rects"][0]))
                                api.mouse_event(k.MOUSEEVENTF_LEFTDOWN,0,0,0,0)
                                time.sleep(.06)
                                api.SetCursorPos(point)
                                api.mouse_event(k.MOUSEEVENTF_LEFTUP,0,0,0,0)
                                time.sleep(.18)
                                assert focused() and value()==source+right and not any(
                                    e["event"]=="replace" for e in events(trace,source))
                                record["cross_item_release_ignored"]=True
                            down_at=time.perf_counter()
                            api.mouse_event(k.MOUSEEVENTF_LEFTDOWN,0,0,0,0)
                            try:
                                if c.get("hold_for_expansion"):
                                    added=wait(lambda:next((e for e in events(trace,source) if e["event"]=="visible"
                                               and len(e["options"])>1),None),"additional rows during held click",4)
                                    assert added["when"]>=down_at and covers(added["screen_rects"][0],point)
                                    record["held_through_expansion"]=True
                                    record["expansion_after_press_ms"]=round(1000*(added["when"]-down_at))
                                time.sleep(.06)
                            finally: api.mouse_event(k.MOUSEEVENTF_LEFTUP,0,0,0,0)
                            time.sleep(.06)
                        finally: api.SetCursorPos(cursor)
                    else:
                        mods,vk=parse_key(keys[slot])
                        modifiers=[v for bit,v in ((1,k.VK_MENU),(2,k.VK_CONTROL),(4,k.VK_SHIFT),(8,k.VK_LWIN)) if mods&bit]
                        for v in modifiers: api.keybd_event(v,0,0,0)
                        try: key(vk)
                        finally:
                            for v in reversed(modifiers): api.keybd_event(v,0,k.KEYEVENTF_KEYUP,0)
                    if c["action"] == "refuse":
                        wait(lambda:"编辑器未采用此项" in gui.GetWindowText(strip) and gui.IsWindowVisible(strip),
                             "failed write notice",4)
                        assert value()==source and sum(e["event"]=="refused" for e in events(trace,source))==1
                        record.update(notice="编辑器未采用此项", readback=value())
                    else:
                        equal(target)
                        record.update(adopted=slot+1,readback=value())
                        if c.get("undo"):
                            wait(lambda:any(e["event"]=="undo-ready" for e in events(trace,source)), "undo registered",4)
                            if c["undo"] == "apply":
                                mods,vk=parse_key(load()["undo_key"])
                                modifiers=[v for bit,v in ((1,k.VK_MENU),(2,k.VK_CONTROL),(4,k.VK_SHIFT),(8,k.VK_LWIN)) if mods&bit]
                                for v in modifiers: api.keybd_event(v,0,0,0)
                                try: key(vk)
                                finally:
                                    for v in reversed(modifiers): api.keybd_event(v,0,k.KEYEVENTF_KEYUP,0)
                                equal(source)
                                record["undo_readback"]=value()
                            else:
                                expected.add(target+"。")
                                assert send(window,"。")
                                equal(target+"。")
                                wait(lambda:any(e["event"]=="undo-expired" for e in events(trace,source)),"undo released after edit",4)
                                record["expired_readback"]=value()
                if c.get("immediate"):
                    time.sleep(1.05)
                    expansions=sum(e["event"]=="expand" for e in events(trace,source))
                    if dwell==800 and not c.get("hold_for_expansion"):
                        assert expansions==0
                    record["old_expansions"]=expansions
            else:
                assert value()==source+right
                if TIMING_MATRIX:
                    notice=wait(lambda:next((e for e in events(trace,source) if e["event"]=="layout"
                                and e["notice"]=="本次没有修改建议"),None),"visible empty proof result",3)
                    assert notice["when"]>=done["when"] and notice["hit"]==-1 and not notice["correct_key"]
                    assert gui.IsWindowVisible(strip) and notice["notice"] in gui.GetWindowText(strip)
                    if c.get("late_words"):
                        assert not notice["boxes"]
                        merged=wait(lambda:next((e for e in events(trace,source) if e["event"]=="layout"
                                    and e["notice"] and e["boxes"]),None),"late continuations beside the notice",1.8)
                        assert merged["origin"]==notice["origin"] and merged["hit"]==-1
                        record["notice_anchored_with_late_predictions"]=len(merged["boxes"])
                    point=tuple(notice["point"])
                    assert gui.WindowFromPoint(point)==strip
                    cursor=gui.GetCursorPos()
                    try:
                        api.SetCursorPos(point)
                        api.mouse_event(k.MOUSEEVENTF_LEFTDOWN,0,0,0,0)
                        api.mouse_event(k.MOUSEEVENTF_LEFTUP,0,0,0,0)
                    finally: api.SetCursorPos(cursor)
                    wait(lambda:not gui.IsWindowVisible(strip) or notice["notice"] not in gui.GetWindowText(strip),
                         "notice timed out",4)
                    assert focused() and value()==source+right
                    if notice["boxes"]: assert gui.IsWindowVisible(strip)
                    if c.get("late_words"): assert gui.IsWindowVisible(strip)
                    if c.get("no_predictions"):
                        assert notice["binding_count"]==0 and not notice["boxes"] and not gui.IsWindowVisible(strip)
                    record.update(notice=notice["notice"],visible_after_ms=round((notice["when"]-t)*1000),
                                  dismissed_after_ms=round((time.perf_counter()-notice["when"])*1000),
                                  predictions_at_notice=len(notice["boxes"]),hotkeys_at_notice=notice["binding_count"],readback=value())
            if TIMING_MATRIX:
                layouts=[e for e in events(trace,source) if e["event"]=="layout"]
                assert layouts and all(tuple(e["timers"])==tuple(c["timers"]) for e in layouts)
                seen={}
                for frame in layouts:
                    for target,rect in frame["boxes"].items():
                        key_id=tuple(frame["caret"]),target
                        assert seen.setdefault(key_id,rect)==rect,"Visible target changed screen position"
                record["all_screen_targets_stable"]=True
                record["frame_count"]=len(layouts)
        except (AssertionError,RuntimeError) as exc:
            record["failure"]=str(exc)
            record["editor_still_source"]=focused() and value()==source+right
            record["events"]=events(trace,source)
        frames=[e for e in events(trace,source) if e["event"]=="visible"]
        if frames:
            first_point=center(frames[0]["screen_rects"][0])
            record["first_screen_point_stable"]=all(covers(e["screen_rects"][0],first_point) for e in frames)
        append(trace.with_suffix(".results.jsonl"),record)
        records.append(record)
        actual=value()
        if not focused() or actual not in expected: raise RuntimeError("Editor safety check stopped the test")
        if actual and actual!=initial: clear(actual)
    return records


if __name__=="__main__" and sys.argv[1]=="--target":
    companion(int(sys.argv[2]),Path(sys.argv[3]))

