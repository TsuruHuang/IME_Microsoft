"""Build the x64 single-file Windows companion in a clean Python 3.12 environment."""
import argparse
from hashlib import file_digest
from importlib.metadata import distribution
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache/standalone"
VERSION = "b11756"
ARCHIVE = f"llama-{VERSION}-bin-win-vulkan-x64.zip"
RUNTIME_SHA = "75ce69fdda503c3d6d3b3401f61369bd072194746ec65fbbc5fd7e749edd2914"

def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream,"sha256").hexdigest()

def prepare(archive, crt):
    CACHE.mkdir(parents=True,exist_ok=True)
    if not archive.is_file():
        url = f"https://github.com/ggml-org/llama.cpp/releases/download/{VERSION}/{ARCHIVE}"
        with NamedTemporaryFile(dir=CACHE, delete=False) as temp:
            path = Path(temp.name)
        try:
            with urlopen(url,timeout=60) as src, path.open("wb") as dst:
                shutil.copyfileobj(src,dst)
            if digest(path) != RUNTIME_SHA:
                raise ValueError("llama.cpp 下载校验失败")
            os.replace(path,archive)
        finally:
            path.unlink(missing_ok=True)
    if digest(archive) != RUNTIME_SHA:
        raise ValueError("llama.cpp ZIP 文件校验失败")
    runtime = CACHE/"runtime"/VERSION
    runtime.mkdir(parents=True,exist_ok=True)
    names = {"llama-server.exe","llama-server-impl.dll","llama-common.dll","llama.dll",
             "ggml.dll","ggml-base.dll","ggml-vulkan.dll","ggml-rpc.dll","mtmd.dll","libomp.dll","LICENSE-LLVM-OpenMP"}
    with ZipFile(archive) as zipped:
        names.update(n for n in zipped.namelist() if n.startswith("ggml-cpu-") and n.endswith(".dll") and "/" not in n)
        for name in sorted(names):
            target = runtime/name
            if target.is_file():
                with zipped.open(name) as src:
                    if digest(target) == file_digest(src,"sha256").hexdigest():
                        continue
            with NamedTemporaryFile(dir=runtime, delete=False) as tmp:
                pending = Path(tmp.name)
            try:
                with zipped.open(name) as src, pending.open("wb") as dst:
                    shutil.copyfileobj(src,dst)
                os.replace(pending,target)
            finally:
                pending.unlink(missing_ok=True)
    if not crt:
        hits=[]
        for base in ("ProgramFiles(x86)","ProgramFiles"):
            vs=Path(os.environ[base])/"Microsoft Visual Studio"
            hits.extend(vs.glob("*/*/VC/Redist/MSVC/*/x64/Microsoft.VC*.CRT"))
        crt=next(iter(sorted(hits,reverse=True)),None)
    if not crt or not (crt/"msvcp140.dll").is_file():
        raise ValueError("请用 --crt-dir 指定 Visual Studio 的 x64 Release CRT 可再发行目录")
    for dll in crt.glob("*.dll"):
        target=runtime/dll.name
        if not target.is_file() or digest(target)!=digest(dll):
            shutil.copy2(dll,target)
    return runtime

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-zip",type=Path,default=CACHE/ARCHIVE)
    parser.add_argument("--crt-dir",type=Path)
    parser.add_argument("--prepare-only",action="store_true")
    parser.add_argument("--source-only", action="store_true", help="仅更新源码分发包")
    args=parser.parse_args()
    if args.source_only:
        package_source()
        return
    runtime=prepare(args.runtime_zip.resolve(),args.crt_dir)
    if args.prepare_only: return
    from comtypes.client import GetModule
    GetModule("UIAutomationCore.dll")
    licenses=CACHE/"licenses"
    licenses.mkdir(exist_ok=True)
    shutil.copytree(ROOT/"packaging/licenses",licenses,dirs_exist_ok=True)
    shutil.copy2(ROOT/"LICENSE.txt",licenses/"companion.txt")
    shutil.copy2(ROOT/"THIRD_PARTY.md",licenses/"THIRD_PARTY.md")
    shutil.copy2(Path(sys.base_prefix)/"LICENSE.txt",licenses/"Python.txt")
    for name in ("pypinyin","comtypes","pywin32","setuptools","pyinstaller","msgpack"):
        dist=distribution(name)
        for file in dist.files:
            if ".dist-info/" in str(file) and file.name.lower().startswith(("license","copying")):
                dest=licenses/name/str(file).split(".dist-info/")[1]
                dest.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(dist.locate_file(file),dest)
    args=[sys.executable,"-m","PyInstaller","--noconfirm","--onefile","--windowed","--noupx",
          "--name","MicrosoftPinyinAssistant","--distpath",str(ROOT/"dist"),"--workpath",str(CACHE/"build"),
          "--specpath",str(CACHE),"--paths",str(ROOT),"--hidden-import","comtypes.gen.UIAutomationClient",
          "--hidden-import","comtypes.gen.stdole","--additional-hooks-dir",str(ROOT/"packaging/hooks"),
          "--exclude-module","jieba.lac_small","--copy-metadata","jieba",
          "--collect-data","pypinyin","--add-data",f"{runtime}:runtime/{VERSION}",
          "--add-data",f"{ROOT/'assets/english'}:assets/english","--add-data",f"{licenses}:licenses",
          "--add-data",f"{ROOT/'assets/term-frequency'}:assets/term-frequency",
          "--add-data",f"{ROOT/'proof-model-profiles.json'}:."]
    profile=json.loads((ROOT/"proof-model-profiles.json").read_text("utf8"))
    for name in profile["source"]:
        args.extend(["--add-data", f"{ROOT/'microsoft_pinyin'/name}:microsoft_pinyin"])
    subprocess.run([*args,str(ROOT/"launch.pyw")],cwd=ROOT,check=True)
    package_source()


def source_files():
    # An allowlist keeps settings, personal dictionaries, weights and caches out of the source distribution.
    files=[ROOT/n for n in ("launch.pyw","启动微软拼音助手.cmd","LICENSE.txt","THIRD_PARTY.md",
                            "README.md","requirements.txt","proof-model-profiles.json")]
    files.extend(ROOT / path for path in (
        "docs/维护指南.md", "docs/现场验收.md", "tests/run_checks.py",
        "tests/benchmarks/reliability.py", "tests/fixtures/reliability.json",
        "tests/benchmarks/term_admission_bench.py", "tests/desktop/app_middle_writeback.py",
        "tests/desktop/universal_manual_desktop.py", "tests/desktop/settings_navigation_check.py",
        "tests/desktop/installer_smoke.py","tests/desktop/controlled_ranges.py",
        "tests/desktop/keyboard_state.py","tests/desktop/middle_edit_desktop.py",
        "tests/desktop/apps_smoke.py","tests/desktop/desktop_smoke.py","tests/desktop/tray_switch_checks.py",
        "tests/desktop/term_learning_smoke.py","tests/desktop/selection_shortcut_desktop.py",
        "tests/desktop/iterative_popup_smoke.py","tests/desktop/proof_options_desktop.py",
        "tests/desktop/build-host.cmd","tests/desktop/PinyinEditHost.cpp","tests/fixtures/proof_options_cases.json",
        "demos/input_verification.py",
    ))
    files.extend((ROOT / "tests/checks").glob("*_check*.py"))
    files.extend((ROOT/"microsoft_pinyin").rglob("*.py"))
    files.extend(ROOT / name for name in (
        "assets/english/english.tsv", "assets/english/settings.json", "assets/term-frequency/NOTICE.txt",
        "assets/term-frequency/small_zh.msgpack.gz", "assets/term-frequency/wordfreq-README.md",
        "packaging/build_windows.py", "packaging/installer.nsi", "packaging/README.md",
        "packaging/requirements-build.txt", "packaging/source-readme.md", "packaging/verify_english.py",
        "packaging/hooks/hook-jieba.py", "packaging/licenses/jieba.txt", "packaging/licenses/llama.cpp.txt",
        "packaging/licenses/rime-ice.txt",
    ))
    return sorted(files)


def package_source():
    files = source_files()
    (ROOT/"dist").mkdir(exist_ok=True)
    destination = ROOT / "dist/MicrosoftPinyinAssistant-source.zip"
    with NamedTemporaryFile(dir=destination.parent, suffix=".zip", delete=False) as temp:
        pending = Path(temp.name)
    try:
        with ZipFile(pending, "w", ZIP_DEFLATED) as out:
            for file in files:
                out.write(file, file.relative_to(ROOT))
        pending.replace(destination)
    finally:
        pending.unlink(missing_ok=True)

if __name__=="__main__":
    main()
