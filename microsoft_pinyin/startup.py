"""Install the per-user Windows Startup shortcut for the tray companion."""
import argparse
import sys
from pathlib import Path

from win32com.client import Dispatch
from win32com.shell import shell, shellcon


def configure(enabled):
    root = Path(__file__).resolve().parents[1]
    startup = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_STARTUP, 0, 0))
    path = startup / "微软拼音助手.lnk"
    if not enabled and not path.exists():
        return path
    link = Dispatch("WScript.Shell").CreateShortcut(str(path))
    launcher = root / "launch.pyw"
    pythonw = root / ".venv/Scripts/pythonw.exe"
    arguments = f'"{launcher}" --login'
    if getattr(sys, "frozen", False):
        launcher = pythonw = Path(sys.executable)
        root = launcher.parent
        arguments = "--login"
    if path.exists() and (Path(link.TargetPath) != pythonw or link.Arguments != arguments):
        raise ValueError(f"同名快捷方式指向其他入口：{path}")
    if enabled:
        if not (launcher.is_file() and pythonw.is_file()):
            raise FileNotFoundError("找不到项目启动入口或 pythonw.exe")
        link.TargetPath = str(pythonw)
        link.Arguments = arguments
        link.WorkingDirectory = str(root)
        link.Description = "登录 Windows 时启动微软拼音助手"
        link.Save()
    else:
        path.unlink()
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disable", action="store_true", help="移除登录启动项")
    print(configure(not parser.parse_args().disable))
