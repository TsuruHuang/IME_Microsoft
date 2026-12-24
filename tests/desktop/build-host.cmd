@echo off
setlocal
cd /d "%~dp0..\.."
if not defined VSCMD_VER (
  for /f "usebackq tokens=*" %%i in (`"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do call "%%i\VC\Auxiliary\Build\vcvars64.bat"
)
if not exist .cache\host mkdir .cache\host
cl /nologo /EHsc /std:c++17 /utf-8 /DUNICODE /D_UNICODE tests\desktop\PinyinEditHost.cpp /Fe.cache\host\PinyinEditHost.exe /Fo.cache\host\PinyinEditHost.obj /link user32.lib gdi32.lib ole32.lib uuid.lib
