# Windows x64 单文件构建

## 安装向导、运行程序和源码包

发布目录在项目根目录的 `dist`。用户安装用 `MicrosoftPinyinAssistant-Setup-x64.exe`，免安装运行用 `MicrosoftPinyinAssistant.exe`，二次开发用 `MicrosoftPinyinAssistant-source.zip`。

使用 Windows x64、64 位 Python 3.12，以及 Visual Studio 的 x64 Release CRT。构建脚本首次获取固定版本的 llama.cpp Vulkan 发行包并核对 SHA-256，也接受用 `--runtime-zip` 指定已下载的同一 ZIP。可用 `--crt-dir` 指定本机可再发行 DLL 目录。

```powershell
py -3.12 -m venv .cache/build-env
.\.cache\build-env\Scripts\python.exe -m pip install -r packaging/requirements-build.txt
.\.cache\build-env\Scripts\python.exe packaging/build_windows.py
```

产物在 `dist`。直接运行 EXE 可打开托盘助手，首次在设置中下载或选择 GGUF。EXE 自解压运行，模型保存在用户目录。直接运行源码时，以上命令也会准备模型服务；只准备服务可加 `--prepare-only`，随后用同一 Python 运行 `launch.pyw`。

推理服务来自 [llama.cpp b11756](https://github.com/ggml-org/llama.cpp/releases/tag/b11756)。英文词表使用 [Rime Ice 固定版本](https://github.com/iDvel/rime-ice/tree/da1fbe602e38f26db846fa10120ee64c2b0324c0/en_dicts) 的 en、en_ext 两份公开字典，保留 3–24 个英文字母的词，按小写去重并保留原大小写。英文词表单独按 GPLv3 提供，来源、处理过程及各组件许可见[第三方声明](../THIRD_PARTY.md)。默认 GGUF 在模型下载模块中固定版本、字节数与 SHA-256。

## 构建当前用户安装向导

先生成或取回已经验收的 `dist/MicrosoftPinyinAssistant.exe`。本次 Setup 直接封装该文件。用 Unicode NSIS 3（本次为 3.08）从项目根目录执行以下命令；编译器不在 PATH 时用其绝对路径替换 `makensis.exe`。

```powershell
makensis.exe /INPUTCHARSET UTF8 packaging\installer.nsi
Get-FileHash .\dist\MicrosoftPinyinAssistant-Setup-x64.exe -Algorithm SHA256
.\.venv\Scripts\python.exe -B tests\desktop\installer_smoke.py
```

Setup 默认在当前用户的 `%LOCALAPPDATA%\Programs\MicrosoftPinyinAssistant` 安装 x64 助手，建立开始菜单入口，注册 Windows「已安装的应用」。安装时先从托盘退出正在运行的助手。支持静默安装 `/S`。若使用 `/D=绝对路径` 指定首次安装目录，请将该参数放在末尾。用 Windows 卸载入口卸载；也可运行安装目录内的 `Uninstall-MicrosoftPinyinAssistant.exe`。配置、术语、下载模型及非安装器创建的文件会保留。登录启动由助手独立管理；若手动启用过，在卸载前运行安装目录中的 `MicrosoftPinyinAssistant.exe --disable-startup` 移除对应登录项。

首次使用在设置的「本地模型」页下载默认 GGUF，或浏览已有文件，点「应用」加载。安装向导不下载模型。签名状态以实际发行文件为准。本次安装器验收覆盖本机临时目录安装、菜单目标、已安装程序注册、占用时升级失败、不占用时同版重装、安装所得托盘启动、卸载和数据保留；换机验证参见[现场验收](../docs/现场验收.md)。

项目原创部分按 [MITNC-1.0](../LICENSE.txt) 分发。更改许可时须重建 EXE、安装程序和源码包。仅更新源码分发文档时，用项目 Python 运行 `packaging/build_windows.py --source-only` 刷新源码 ZIP。维护要点见[维护指南](../docs/维护指南.md)。
