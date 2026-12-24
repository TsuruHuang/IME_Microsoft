"""Check the release installer without replacing the daily executable or registering a second installation over one."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import winreg

import win32con
import win32file
import win32gui
from win32com.client import Dispatch
from win32com.shell import shell, shellcon

ROOT = Path(__file__).resolve().parents[2]
APP = "MicrosoftPinyinAssistant.exe"
KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\MicrosoftPinyinAssistant"


def sha(path):
    if path.exists():
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    return None


def registered_path():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return Path(winreg.QueryValueEx(key, "InstallLocation")[0])
    except FileNotFoundError:
        return None


def wait(check):
    end = time.monotonic()+30
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(.15)
    raise RuntimeError("Timed out waiting for " + repr(check))


def main():
    setup = ROOT/"dist/MicrosoftPinyinAssistant-Setup-x64.exe"
    release = ROOT/"dist"/APP
    local = Path(os.environ["LOCALAPPDATA"])
    programs = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAMS, 0, 0))
    link = programs/"微软拼音助手/微软拼音助手.lnk"
    if registered_path() or link.exists() or link.parent.exists():
        raise RuntimeError("Use a fresh test account with no installer registration or menu group")
    protected = [local/"Programs/MicrosoftPinyinAssistant"/APP, local/"PersonalIME/microsoft-pinyin-companion.json",
                 local/"PersonalIME/microsoft-pinyin-terms.json"]
    before = [sha(p) for p in protected]
    with tempfile.TemporaryDirectory(prefix="微软拼音 安装验收 ") as tmp:
        target = Path(tmp)/"Program Files"/"微软拼音助手"
        exe = target/APP
        uninstall = target/"Uninstall-MicrosoftPinyinAssistant.exe"
        # NSIS consumes everything after /D= verbatim, including spaces.
        cmd = f'"{setup}" /S /D={target}'
        try:
            subprocess.run(cmd, check=True, timeout=90)
            assert sha(exe)==sha(release) and uninstall.is_file() and registered_path()==target
            assert Path(Dispatch("WScript.Shell").CreateShortcut(str(link)).TargetPath)==exe
            sentinel=target/"用户保留文件.txt"
            sentinel.write_text("preserve","utf8")
            handle=win32file.CreateFile(str(exe),win32con.GENERIC_READ,win32con.FILE_SHARE_READ,None,
                                        win32con.OPEN_EXISTING,0,None)
            try:
                blocked=subprocess.run(cmd,timeout=90)
            finally:
                handle.Close()
            assert blocked.returncode and sha(exe)==sha(release) and registered_path()==target
            subprocess.run(cmd,check=True,timeout=90)
            assert sha(exe)==sha(release) and sentinel.read_text("utf8")=="preserve"
            profile=Path(tmp)/"profile"
            prefs=profile/"PersonalIME/microsoft-pinyin-companion.json"
            prefs.parent.mkdir(parents=True)
            prefs.write_text('{"enabled":false}',"utf8")
            proc=subprocess.Popen([str(exe),"--login","--test-pid",str(os.getpid())],
                                  env=dict(os.environ, LOCALAPPDATA=str(profile)))
            try:
                w=wait(lambda: win32gui.FindWindow("PersonalIME.MicrosoftPinyin.Companion"+str(os.getpid()),None))
                win32gui.PostMessage(w,win32con.WM_CLOSE,0,0)
                assert proc.wait(timeout=30)==0
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(10)
        finally:
            if registered_path()==target and uninstall.exists():
                subprocess.run([str(uninstall),"/S"],check=True,timeout=90)
                wait(lambda: not exe.exists() and not uninstall.exists() and registered_path() is None)
        assert not link.exists() and sentinel.read_text("utf8")=="preserve"
    assert before==[sha(p) for p in protected]
    result=dict(setup=setup.name,sha256=sha(setup),bytes=setup.stat().st_size,payload_sha256=sha(release),
                isolated_install=True,menu_target_verified=True,uninstall_registration=True,
                locked_upgrade_exit=blocked.returncode,unlocked_same_version_reinstall=True,packaged_tray_started=True,
                uninstall_verified=True,unowned_file_preserved=True,daily_files_unchanged=True)
    out = ROOT / ".cache/runs/acceptance-installer.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n","utf8")
    print(result)


if __name__=="__main__":
    main()
