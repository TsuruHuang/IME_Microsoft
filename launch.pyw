"""Start the desktop companion and display startup failures when launched without a console."""
from ctypes import windll
from pathlib import Path
import subprocess
import sys


def launch():
    if not getattr(sys, "frozen", False) and sys.prefix == sys.base_prefix:
        # Windows file associations and a restarted venv's base process may both
        # invoke system pythonw. Prefer the project's prepared environment there.
        script = Path(__file__).resolve()
        pythonw = script.parent / ".venv/Scripts/pythonw.exe"
        if pythonw.is_file():
            subprocess.Popen([str(pythonw), str(script), *sys.argv[1:]], cwd=script.parent)
            return
    from microsoft_pinyin.__main__ import main
    main()


if __name__ == "__main__":
    try:
        launch()
    except ModuleNotFoundError as error:
        windll.user32.MessageBoxW(None, f"缺少组件 {error.name}。请使用独立版 EXE，或按 README 安装源码运行环境。", "微软拼音助手启动失败", 0x10)
    except Exception as error:
        windll.user32.MessageBoxW(None, str(error), "微软拼音助手启动失败", 0x10)
