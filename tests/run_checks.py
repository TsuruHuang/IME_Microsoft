"""Run the bundled quick Windows checks, one interpreter per module."""
from pathlib import Path
import subprocess
import sys


def main():
    tests = Path(__file__).resolve().parent
    modules = sorted((tests / "checks").glob("*_check*.py"))
    if not modules:
        raise SystemExit("没有找到快速检查脚本")
    failed = []
    for module in modules:
        print(f"\n{module.name}", flush=True)
        result = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "discover", "-s", str(module.parent), "-p", module.name],
            cwd=tests.parent,
        )
        if result.returncode:
            failed.append(module.name)
    print(f"\n{len(modules) - len(failed)}/{len(modules)} 个检查脚本通过。", flush=True)
    if failed:
        raise SystemExit("失败脚本 " + ", ".join(failed))


if __name__ == "__main__":
    main()
