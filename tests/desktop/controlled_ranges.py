"""Project-root test. Two hidden synthetic RichEdit controls. Never send system keystrokes."""
from pathlib import Path
from unittest.mock import patch,Mock
import sys,time,json
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/'tests/checks')]
import tkinter as tk
import comtypes,win32con as k,win32gui as g
from demos.input_verification import Demo
from microsoft_pinyin import desktop as d
from microsoft_pinyin.__main__ import inserted_at_caret,moved_inside_text
from microsoft_pinyin.terms import DraftWindow
from recent_proof_checks import RecentChecks
root=tk.Tk()
with patch.object(Demo,'start',lambda self:None):
    demo=Demo(root,True)
a,b=demo.edits['A'],demo.edits['B']
assert a!=b and g.GetAncestor(a,2)==g.GetAncestor(b,2)==demo.window
out={}
def in_thread(fn):
    def worker():
        comtypes.CoInitialize()
        try:
            return fn()
        finally:comtypes.CoUninitialize()
    task=demo.pool.submit(worker)
    deadline=time.monotonic()+5
    while not task.done() and time.monotonic()<deadline:
        root.update()
        time.sleep(.001)
    return task.result(timeout=1)
def put(h,text,pos):
    if text is not None:
        g.SendMessage(h,k.WM_SETTEXT,0,text)
        assert g.GetWindowTextLength(h)==len(text), (len(text),len(g.GetWindowText(h)),g.GetWindowTextLength(h))
    g.SendMessage(h,0xb1,pos,pos)
def snapshot(h):
    desk=d.Desktop()
    field=desk.automation.ElementFromHandle(h)
    text=field.GetCurrentPattern(d.uia.UIA_TextPatternId).QueryInterface(d.uia.IUIAutomationTextPattern)
    sel=text.GetSelection().GetElement(0)
    assert sel.CompareEndpoints(0,sel,1)==0
    bounds=text.DocumentRange
    left,right=sel.Clone(),sel.Clone()
    left.MoveEndpointByUnit(0,0,-256)
    right.MoveEndpointByUnit(1,0,64)
    return d.Caret(demo.window,tuple(field.GetRuntimeId()),(0,0,1,16),left.GetText(512),right.GetText(128),'',False,
                   d.tail_distance(right,bounds),d.tail_distance(left,bounds,endpoint=0))
def at(text,pos):
    put(a,text,pos)
    return in_thread(lambda:snapshot(a))
def measure(s):
    return [s.head_distance,len(s.left),len(s.right),s.tail_distance]
def race(old,other):
    # Feed a controlled switch between the validated snapshot and GetFocusedElement.
    desk=d.Desktop()
    auto=desk.automation
    focus=auto.ElementFromHandle(other)
    assert tuple(focus.GetRuntimeId())!=old.control or a==other
    desk.automation=Mock()
    class Focused:
        CurrentHasKeyboardFocus=True
        def __getattr__(self,name):return getattr(focus,name)
    desk.automation.GetFocusedElement.return_value=Focused()
    desk.automation.CompareElements.side_effect=lambda x,y:x is y
    desk.snapshot=Mock(return_value=old)
    calls=[]
    # The foreground/keyboard focus answers are controlled. Use the real production
    # SendMessageTimeoutW path against these two RichEdit controls only.
    def focus_info(thread,ptr):
        assert other in (a,b) and g.GetAncestor(other,2)==demo.window
        ptr._obj.focus=other
        return True
    actual_send=d.send
    def guarded_send(window,word,**kw):
        assert window==demo.window and word=='office'
        calls.append(word)
        return actual_send(window,word,**kw)
    with patch.object(d.win32gui,'GetForegroundWindow',return_value=demo.window),patch.object(d,'send',guarded_send),patch.object(d.user32,'GetGUIThreadInfo',side_effect=focus_info),patch.object(d,'send_keys',side_effect=AssertionError('never route to foreground')):
        result=desk.replace_prefix(old,'ofice','office')
    return dict(result=result,calls=calls)
try:
    for title,target,txt in [('stable',a,'B ofice'),('switch',b,'B ofice'),('different',b,'B paper')]:
        s=at('A ofice',7)
        put(b,txt,7)
        r=in_thread(lambda:race(s,target))
        out[title]=dict(**r,A=g.GetWindowText(a),B=g.GetWindowText(b))
        print(title,out[title])
    first='甲'*880
    second='乙'*880
    before=at(first,80)
    same=at(None,720)
    def consult(live):
        desk=d.Desktop()
        element=desk.automation.ElementFromHandle(a)
        desk.focused_editor=Mock(return_value=element)
        desk.snapshot=Mock(return_value=live)
        return moved_inside_text(before,live,desk.prior_anchor_matches)
    match=in_thread(lambda:consult(same))
    swap=at(second,720)
    out['move']={'first':measure(before),'same':measure(same),'different':measure(swap),
                 'same_trigger':match,'different_trigger':in_thread(lambda:consult(swap))}
    print(out['move'])
    app=RecentChecks().app()
    app.drafts=DraftWindow(30)
    app.settings.update(learn_terms=True,delay_ms=5000,proof_delay_ms=5000,keys=['Ctrl+1'])
    app.terms=Mock(error='disable idle job')
    app.future=app.review=app.last=None
    app.schedule=Mock(wraps=app.schedule)
    restored=[]
    for line in ['本次复核P3检测头的输出。','需要对比P3检测头参数。','报告提及P3检测头。']:
        blank=at('',0)
        full=at(line,len(line))
        for s in [blank,full,None]:
            app.desktop.snapshot.return_value=s
            app.tick()
        restored.append(dict(blank=measure(blank),loaded=measure(full),inserted=inserted_at_caret(blank,full)))
    out['restore']=dict(cases=restored,samples=app.drafts.samples(),schedule_calls=app.schedule.call_count,confirmed_calls=app.edit_events.confirms.call_count)
    print(out['restore'])
    prev=at('保留原文',4)
    g.SendMessage(a,0xc2,1,'新增')
    live=at(None,6)
    correct=DraftWindow(30)
    correct.observe(prev,live,inserted_at_caret(prev,live),time.monotonic())
    out['positive_control']=correct.samples()
    print(out['positive_control'])
    assert out['stable']['A']=='A office' and out['stable']['calls']==['office']
    assert not out['switch']['calls'] and out['switch']['B']=='B ofice' and not out['different']['calls']
    assert out['move']['same_trigger'] and not out['move']['different_trigger']
    assert not out['restore']['samples'] and not out['restore']['schedule_calls']
    assert list(out['positive_control'])==['新增']
finally:
    Path(sys.argv[1]).write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf8')
    demo.pool.shutdown(wait=True,cancel_futures=True)
    root.destroy()
    g.DeleteObject(demo.input_font)


