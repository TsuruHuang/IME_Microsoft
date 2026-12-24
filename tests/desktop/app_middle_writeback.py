"""Use the real write paths only on an exact synthetic draft in the named foreground app."""
import argparse
import json
from pathlib import Path
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import win32gui
import win32process
from microsoft_pinyin.desktop import Caret, Desktop, executable_name, send, send_keys


def installed(app, automatic=False):
    from microsoft_pinyin.preferences import load, parse_key
    hwnd = win32gui.GetForegroundWindow()
    pid = win32process.GetWindowThreadProcessId(hwnd)[1]
    assert executable_name(pid) == app
    desk = Desktop(pid)
    first = "Our ofice is open"
    right = "习模型。"
    suffix = "。我们使用机器" + right
    seed = first[:-1] if automatic else first
    complete = seed + suffix
    settings = load()
    tray = win32gui.FindWindow("PersonalIME.MicrosoftPinyin.Companion", None)
    assert tray and settings["top_row"] and settings["request_key"] and settings["correct_key"]

    def wait_for(fn, seconds=5):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            assert win32gui.GetForegroundWindow() == hwnd
            result = fn()
            if result:
                return result
            time.sleep(.04)
        raise AssertionError("Timed out at " + fn.__name__)

    def exact(left, right):
        s = desk.snapshot()
        return (isinstance(s, Caret) and s.window == hwnd and not s.composing and s.left == left and s.right == right
                and s.head_distance == s.tail_distance == 0 and s)

    def chord(spec):
        mods, key = parse_key(spec)
        assert key not in (4, 5, 6)
        codes = [vk for bit, vk in ((1, 18), (2, 17), (4, 16), (8, 91)) if mods & bit] + [key]
        assert send_keys(hwnd, [(vk, 0, 0) for vk in codes])
        time.sleep(.09)
        assert send_keys(hwnd, [(vk, 0, 2) for vk in reversed(codes)])

    def title():
        return win32gui.GetWindowText(tray) if win32gui.IsWindowVisible(tray) else ""

    wait_for(lambda: exact(complete, ""), 2)
    assert send_keys(hwnd, [(37, 0, flag) for _ in suffix for flag in (0, 2)])
    wait_for(lambda: exact(seed, suffix))
    time.sleep(.35)
    if automatic:
        assert send(hwnd, first[-1])
        wait_for(lambda: exact(first, suffix))
    else:
        chord(settings["request_key"])
    time.sleep(.6)
    def correction():
        return next((r for r in title().split(" | ") if "→ office" in r and r.endswith(settings["correct_key"])), "")
    proof = wait_for(correction, 12)
    assert exact(first, suffix)
    chord(settings["correct_key"])
    revised = first.replace("ofice", "office")
    wait_for(lambda: exact(revised, suffix))
    time.sleep(.45)
    assert exact(revised, suffix)
    bridge = suffix[:-len(right)]
    assert send_keys(hwnd, [(39, 0, flag) for _ in bridge for flag in (0, 2)])
    left = revised + bridge
    wait_for(lambda: exact(left, right))
    time.sleep(.35)
    if not automatic:
        chord(settings["request_key"])
    def prediction():
        if not exact(left, right):
            return ""
        snapshot = title()
        for row in snapshot.split(" | "):
            match = re.fullmatch(r"(?:AI )?([\u3400-\u9fff]+)  1", row)
            if match:
                time.sleep(.15)
                if row in title().split(" | ") and exact(left, right):
                    return match[1]
        return ""
    word = wait_for(prediction, 12)
    assert exact(left, right)
    assert send_keys(hwnd, [(49, 0, 0)])
    time.sleep(.08)
    assert send_keys(hwnd, [(49, 0, 2)])
    wait_for(lambda: exact(left + word, right))
    time.sleep(.45)
    assert exact(left + word, right)
    return {"app": app, "trigger": "automatic" if automatic else "request_key", "proof_row": proof, "after_proof": revised + "|" + suffix,
            "prediction": word, "after_prediction": left + word + "|" + right, "stable_after_ms": 450}


def run(app):
    hwnd = win32gui.GetForegroundWindow()
    pid = win32process.GetWindowThreadProcessId(hwnd)[1]
    assert executable_name(pid) == app, "Foreground application changed"
    desktop = Desktop(pid)

    def check(left, identity=None):
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            state = desktop.snapshot()
            if (isinstance(state, Caret) and state.window == hwnd and not state.composing
                    and state.left == left and state.right == "ZZ"
                    and state.head_distance == state.tail_distance == 0
                    and (identity is None or state.control == identity)):
                return state
            time.sleep(.03)
        raise AssertionError("Exact draft, logical caret and both editor edges required")

    original = check("IMEtest ofice")
    assert desktop.replace_prefix(original, "ofice", "office")
    corrected = check("IMEtest office", original.control)
    assert desktop.snapshot() == corrected and send(hwnd, "甲")
    final = check("IMEtest office甲", original.control)
    time.sleep(.45)
    check(final.left, original.control)
    return {"app": app, "fixed_suggestions": True, "input": original.left + "|" + original.right,
            "correction": corrected.left + "|" + corrected.right,
            "insertion": final.left + "|" + final.right, "stable_after_ms": 450}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("app", choices=("claude.exe", "antigravity.exe", "qq.exe", "weixin.exe"))
    parser.add_argument("output", type=Path)
    parser.add_argument("--installed", action="store_true")
    parser.add_argument("--automatic", action="store_true", help="insert n at the caret and wait for automatic suggestions")
    args = parser.parse_args()
    result = installed(args.app, args.automatic) if args.installed or args.automatic else run(args.app)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
