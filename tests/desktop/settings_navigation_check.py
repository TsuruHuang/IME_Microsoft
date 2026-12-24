"""Exercise the real settings widgets using a temporary preferences file."""
import ctypes
import json
from pathlib import Path
import sys
import tempfile
from tkinter import ttk
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from microsoft_pinyin import preferences
from microsoft_pinyin.settings_ui import ITERATIVE, PAGES, SettingsWindow, STRATEGIES


def widgets(parent):
    for child in parent.winfo_children():
        yield child
        yield from widgets(child)


def capture(window, path):
    from PIL import ImageGrab
    window.update()
    x,y=window.winfo_rootx(),window.winfo_rooty()
    ImageGrab.grab(bbox=(x,y,x+window.winfo_width(),y+window.winfo_height()),all_screens=True).save(path)


def main():
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    runs = ROOT / ".cache/runs"
    runs.mkdir(parents=True, exist_ok=True)
    out = runs / "acceptance-settings-navigation.json"
    image = runs / "settings-proof-preview.png"
    report={}
    with tempfile.TemporaryDirectory() as tmp, patch.object(preferences,"PREFS",Path(tmp)/"prefs.json"):
        prefs=preferences.load()
        model=Path(tmp)/"fixture.gguf"
        model.write_bytes(b"GGUF")
        prefs.update(model=str(model),iterative_proof=True,proof_strategy="充分复核",selection_strategy="平衡",
                     proof_dwell_ms=0,proof_delay_ms=0,iterative_prompt="保留专有名词，只提示明确的错误。")
        preferences.save(prefs)
        ui=SettingsWindow(prefs,preferences.save)
        try:
            ui.root.update()
            page=ui.pages["自动纠错"]
            modes={b.cget("text"):b for b in widgets(page) if isinstance(b,ttk.Radiobutton)}
            assert list(modes)==[ITERATIVE,*STRATEGIES] and ui.auto_mode.get()==ITERATIVE
            assert ui.nav.selection()==("自动纠错",) and ui.prompt.winfo_ismapped() and not ui.dwell_frame.winfo_ismapped()
            # Capture the default prompt, then put the custom draft back.
            draft=ui.prompt.get("1.0","end-1c")
            ui.restore_prompt()
            capture(ui.root,image)
            ui.prompt.delete("1.0","end")
            ui.prompt.insert("1.0",draft)
            for name in [*STRATEGIES,ITERATIVE]:
                modes[name].invoke()
                ui.root.update()
                assert ui.prompt.winfo_ismapped()==(name==ITERATIVE)
                assert ui.dwell_frame.winfo_ismapped()==(name!=ITERATIVE)
                ui.button.invoke()
                ui.finished("ok",applied=True)
                cfg=preferences.load()
                assert cfg["iterative_proof"]==(name==ITERATIVE)
                assert cfg["proof_strategy"]==(name if name!=ITERATIVE else STRATEGIES[-1])
                assert cfg["selection_strategy"]=="平衡" and cfg["iterative_prompt"]==draft
                assert {k:v for k,v in cfg.items() if k not in ("proof_strategy","iterative_proof")}=={
                    k:v for k,v in prefs.items() if k not in ("proof_strategy","iterative_proof")}
            ui.proofread.set(False)
            ui.root.update()
            assert not ui.proof_body.winfo_ismapped()
            ui.proofread.set(True)
            for name in PAGES:
                ui.nav.selection_set(name)
                ui.root.update()
                assert all(p.winfo_ismapped()==(key==name) for key,p in ui.pages.items())
                assert ui.button.winfo_ismapped()
            ui.root.geometry("540x340")
            ui.nav.selection_set("快捷键")
            ui.root.update()
            assert ui.scroll.winfo_ismapped() and ui.button.winfo_ismapped()
            ui.canvas.yview_moveto(1.0)
            ui.root.update()
            assert ui.canvas.yview()[1]>.99
            ui.nav.selection_set("本地模型")
            ui.root.update()
            cache, label = ui.numbers["prompt_cache_mb"]
            assert label == "缓存上限（MB）" and cache.get() == "512"
            cache_input = next(w for w in widgets(ui.pages["本地模型"])
                               if isinstance(w,ttk.Spinbox) and w.cget("textvariable")==str(cache))
            assert cache_input.winfo_ismapped()
            for invalid in ("", "-1", "256.5", "2147483648"):
                cache.set(invalid)
                ui.nav.selection_set("自动纠错")
                with patch("microsoft_pinyin.settings_ui.messagebox.showerror") as error:
                    ui.button.invoke()
                    error.assert_called_once()
                assert ui.nav.selection()==("本地模型",) and preferences.load()["prompt_cache_mb"]==512
            for value in (256,0):
                cache_input.delete(0,"end")
                cache_input.insert(0,str(value))
                ui.button.invoke()
                ui.finished("ok",applied=True)
                assert preferences.load()["prompt_cache_mb"]==value
            ui.nav.selection_set("框选检查")
            ui.root.update()
            selected_modes={b.cget("text"):b for b in widgets(ui.pages["框选检查"]) if isinstance(b,ttk.Radiobutton)}
            assert list(selected_modes)==[ITERATIVE,*STRATEGIES]
            selected_modes[ITERATIVE].invoke()
            ui.request_key.set("Ctrl++")
            ui.undo_key.set("侧键1")
            ui.button.invoke()
            ui.finished("ok",applied=True)
            assert preferences.load()["selection_strategy"]==ITERATIVE
            report["selection_modes"]=list(selected_modes)
            report.update(pages=list(PAGES),auto_modes=list(modes),other_preferences_preserved=True,
                          small_window_scroll=True,preview=image.name,
                          prompt_cache_mb={"default":512,"saved":[256,0],"invalid_rejected":True})
        finally:
            ui.root.destroy()
        saved=preferences.load()
        saved.update(iterative_proof=False,proof_strategy="快速")
        ui=SettingsWindow(saved,preferences.save)
        try:
            ui.root.update()
            assert ui.auto_mode.get()=="快速" and not ui.prompt.winfo_ismapped() and ui.dwell_frame.winfo_ismapped()
            assert ui.selection_mode.get()==ITERATIVE and ui.request_key.get()=="Ctrl++" and ui.undo_key.get()=="侧键1"
            assert ui.numbers["prompt_cache_mb"][0].get()=="0"
            report["reopened_traditional_mode"]="快速"
        finally:
            ui.root.destroy()
    out.write_text(json.dumps(report,ensure_ascii=False,indent=2),"utf8")
    print(report)


if __name__=="__main__":
    main()
