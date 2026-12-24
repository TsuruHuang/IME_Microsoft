import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from .backend import DEFAULT_PROMPT_CACHE_MB, MAX_PROMPT_CACHE_MB, MODELS, installed_models, devices
from .proof_options import STRATEGIES
from .iterative_review import ITERATIVE
from .recent_proof import DWELL_SECONDS

PREFS = Path(os.environ["LOCALAPPDATA"]) / "PersonalIME/microsoft-pinyin-companion.json"
DEFAULT_DELAY_MS = 160
MAX_DELAY_MS = 5000
# Setting name: (default, minimum, maximum), dimensions in 96-DPI units.
NUMERIC = {
    "delay_ms": (DEFAULT_DELAY_MS, 0, MAX_DELAY_MS),
    "proof_delay_ms": (900, 0, MAX_DELAY_MS),
    "proof_dwell_ms": (round(DWELL_SECONDS * 1000), 0, MAX_DELAY_MS),
    "prediction_hide_seconds": (5, 0, 3600),
    "proof_hide_seconds": (2, 0, 3600),
    "prompt_cache_mb": (DEFAULT_PROMPT_CACHE_MB, 0, MAX_PROMPT_CACHE_MB),
    "cell_width": (62, 40, 160),
    "row_height": (36, 28, 72),
    "panel_width": (900, 240, 1800),
}
SIZE_FIELDS = ("cell_width","row_height","panel_width")
SIZE_PRESETS = {
    "紧凑": (48,30,640),
    "微软标准": tuple(NUMERIC[name][0] for name in SIZE_FIELDS),
    "宽松": (80,44,1100),
}
MODIFIERS = {"Ctrl":2, "Alt":1, "Shift":4, "Win":8}
MOUSE_KEYS = {4,5,6}
NAMED = {"ESC":27, "TAB":9, "SPACE":32, "ENTER":13, "BACKSPACE":8, "INSERT":45, "DELETE":46,
         "HOME":36, "END":35, "PAGEUP":33, "PAGEDOWN":34, "LEFT":37, "UP":38, "RIGHT":39, "DOWN":40,
         "NUM+":107, "NUM-":109, "NUM.":110, "NUM*":106, "NUM/":111,
         "MOUSE3":4, "MOUSE4":5, "MOUSE5":6, "中键":4, "侧键1":5, "侧键2":6,
         "鼠标中键":4, "鼠标侧键1":5, "鼠标侧键2":6, "MBUTTON":4, "XBUTTON1":5, "XBUTTON2":6,
         **{f"F{i}":111+i for i in range(1,25)}, **{f"NUM{i}":96+i for i in range(10)}}
# US / Microsoft Pinyin keyboard positions. Plus and equals share an OEM key.
OEM_KEYS = {"=+":0xBB,"-_":0xBD,".>":0xBE,",<":0xBC,"/?":0xBF,";:":0xBA,
            "'\"":0xDE,"[{":0xDB,"]}":0xDD,"\\|":0xDC,"`~":0xC0}
PUNCTUATION = {pair[0]:(0,vk) for pair,vk in OEM_KEYS.items()}
PUNCTUATION.update({pair[1]:(4,vk) for pair,vk in OEM_KEYS.items()})
PUNCTUATION.update({symbol:(4,ord(digit)) for digit,symbol in zip("1234567890","!@#$%^&*()")})


def parse_key(value):
    key = value.strip().upper()
    mods = 0
    while match := re.match(r"^(CTRL|ALT|SHIFT|WIN)\s*\+\s*",key):
        flag = MODIFIERS[match[1].title()]
        if mods & flag:
            raise ValueError("组合键的修饰键重复")
        mods |= flag
        key = key[match.end():]
    key = {"PLUS":"+","MINUS":"-","PERIOD":".","NUMADD":"NUM+","NUMSUB":"NUM-","NUMDECIMAL":"NUM."}.get(key,key)
    if key in PUNCTUATION:
        shift,vk = PUNCTUATION[key]
        return mods|shift,vk
    if key in NAMED:
        vk = NAMED[key]
    elif len(key) == 1 and key.isascii() and key.isalnum():
        vk = ord(key)
    else:
        raise ValueError("无法识别快捷键，可填写 Ctrl++、Alt+.、Num-、F8 或 Ctrl+Mouse4")
    if not mods and vk not in MOUSE_KEYS|{27,106,107,109,110,111} and not 112<=vk<=135:
        raise ValueError("字母、数字和导航键请搭配 Ctrl、Alt、Shift 或 Win")
    return mods,vk


APP_LISTS = {"no_prediction_apps":"续词", "no_proof_apps":"自动纠错", "no_learning_apps":"术语学习"}


def app_names(values):
    names = []
    for value in values:
        name = value.strip().casefold()
        if not name:
            continue
        if not re.fullmatch(r'[^<>:"/\\|?*\x00-\x1f]+\.exe', name):
            raise ValueError("请输入程序文件名，例如 chrome.exe")
        if name not in names:
            names.append(name)
    return names


def defaults():
    files = installed_models()
    model = next((p for p in files if "Qwen3.5-2B-" in p.name), next(iter(files), MODELS/"Qwen3.5-2B-Q4_K_M.gguf"))
    gpu = [name for name,_ in devices()]
    device = "Vulkan1" if "Vulkan1" in gpu else next(iter(gpu),"CPU")
    return {"enabled":True, "model":str(model), "device":device, "keys":[f"Ctrl+{i}" for i in range(1,10)],
            "proof_strategy":"平衡", "selection_strategy":"充分复核", "other_correct_keys":["",""],
            "dismiss":"Esc", "correct_key":"F7", "top_row":True, "probabilities":False, "proofread":True, "punctuation":False,
            "learn_terms":False, "term_window":30, "protect_term_across_caret":True,
            "undo_key":"Ctrl+Alt+Backspace", "request_key":"Ctrl+Alt+F8", **{key:[] for key in APP_LISTS},
            "prediction_auto_hide":False, "proof_auto_hide":False,
            "iterative_proof":True, "iterative_prompt":"", "spelling_filter":False, "near_sound":False, "fast_prediction":True, "manual_gap":True,
            "infill_prediction":True, "caret_prediction":True,
            **{name: limits[0] for name,limits in NUMERIC.items()}}


def load(warnings=None):
    settings = defaults()
    if PREFS.is_file():
        try:
            stored = json.loads(PREFS.read_text("utf-8-sig"))
            if not isinstance(stored, dict):
                raise ValueError("配置根节点无效")
        except (OSError, ValueError):
            if warnings is not None:
                warnings.append("配置无法读取，已使用默认值")
            return settings
        settings.update({k:v for k,v in stored.items() if k in settings and type(v) is type(settings[k])})
        fallback = [f"Ctrl+{i}" for i in range(1,10)]
        if len(settings["keys"]) not in (3,9):
            settings["keys"] = fallback
        def valid(key, default):
            try:
                parse_key(key)
                return key
            except (ValueError, AttributeError):
                return default
        settings["keys"] = [valid(key, fallback[i]) if key != "" else "" for i,key in enumerate(settings["keys"])]
        settings["dismiss"] = valid(settings["dismiss"], "Esc")
        if "top_row" not in stored:
            # Migrate the earlier keypad-first scheme without changing the model.
            if settings["dismiss"].upper() in {f"NUM{i}" for i in range(10)}:
                settings["dismiss"] = "Esc"
            settings["keys"] = [f"Ctrl+{i}" if key.upper() in {f"NUM{n}" for n in range(10)} else key
                                for i,key in enumerate(settings["keys"],1)]
    for key in APP_LISTS:
        valid_names = []
        for value in settings[key]:
            try:
                valid_names.extend(app_names([value]))
            except (ValueError, AttributeError):
                if warnings is not None:
                    warnings.append("已跳过无效的程序文件名")
        settings[key] = list(dict.fromkeys(valid_names))
    if len(settings["keys"]) == 3:
        settings["keys"] = [*settings["keys"], *(f"Ctrl+{i}" for i in range(4,10))]
    for name,(default,minimum,maximum) in NUMERIC.items():
        value = settings[name]
        if type(value) is not int or not minimum <= value <= maximum:
            settings[name] = default
    settings["keys"] = [key.strip() for key in settings["keys"]]
    if type(settings["term_window"]) is not int or not 3<=settings["term_window"]<=100:
        settings["term_window"]=30
    if type(settings["protect_term_across_caret"]) is not bool:
        settings["protect_term_across_caret"] = True
    for name in ("prediction_auto_hide", "proof_auto_hide"):
        if type(settings[name]) is not bool:
            settings[name] = False
    occupied = {parse_key(key) for key in [*settings["keys"], settings["dismiss"]] if key}
    try:
        correct = parse_key(settings["correct_key"])
    except (AttributeError, ValueError):
        correct = None
    if correct is None or correct in occupied:
        settings["correct_key"] = next(key for key in ("F7", *(f"F{i}" for i in range(1,25)))
                                       if parse_key(key) not in occupied)
    occupied.add(parse_key(settings["correct_key"]))
    other=settings.get("other_correct_keys")
    other=other if isinstance(other,list) else []
    keys=[]
    for value in (other+["",""])[:2]:
        try:
            chord=parse_key(value) if isinstance(value,str) and value else None
        except ValueError:
            chord=None
        keys.append(value if chord and chord not in occupied else "")
        if chord: occupied.add(chord)
    settings["other_correct_keys"]=keys
    for name in ("undo_key","request_key"):
        if not settings[name]:
            continue
        try:
            chord = parse_key(settings[name])
            if chord in occupied:
                settings[name] = ""
            occupied.add(chord)
        except ValueError:
            settings[name] = ""
    if settings["proof_strategy"] not in STRATEGIES: settings["proof_strategy"]="平衡"
    if settings["selection_strategy"] not in (ITERATIVE,*STRATEGIES): settings["selection_strategy"]="充分复核"
    return settings


def save(settings,path=None):
    path=PREFS if path is None else path
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        original = path.read_bytes()
        try:
            if not isinstance(json.loads(original.decode("utf-8-sig")), dict):
                raise ValueError("无效配置")
        except ValueError:
            from hashlib import sha256
            backup = path.with_suffix(f".{sha256(original).hexdigest()[:12]}.invalid")
            if not backup.exists():
                backup.write_bytes(original)
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as temp:
        json.dump(settings,temp,ensure_ascii=False,indent=2)
    os.replace(temp.name,path)

