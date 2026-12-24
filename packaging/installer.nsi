Unicode true
RequestExecutionLevel user
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!define APP "MicrosoftPinyinAssistant.exe"
!define TITLE "微软拼音助手"
!define UNKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\MicrosoftPinyinAssistant"
!define LINK "$SMPROGRAMS\微软拼音助手\微软拼音助手.lnk"
Name "${TITLE}"
OutFile "..\dist\MicrosoftPinyinAssistant-Setup-x64.exe"
InstallDir "$LOCALAPPDATA\Programs\MicrosoftPinyinAssistant"
SetCompressor /FINAL zlib
ShowInstDetails show
VIProductVersion "2026.12.23.2"
VIAddVersionKey "ProductName" "${TITLE}"
VIAddVersionKey "FileDescription" "微软拼音助手 · Windows x64 安装程序"
VIAddVersionKey "FileVersion" "2026.12.23.2"
VIAddVersionKey "LegalCopyright" "Copyright (c) 2026 TsuruHuang. MITNC-1.0. Third-party licenses apply."

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\${APP}"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP|MB_OK "本程序需要 Windows x64。" /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
  SetRegView 64
  SetShellVarContext current
  ReadRegStr $0 HKCU "${UNKEY}" "InstallLocation"
  ${If} $0 != ""
    StrCpy $INSTDIR $0
  ${EndIf}
FunctionEnd

Section
  ReadRegStr $0 HKCU "${UNKEY}" "InstallLocation"
  ${If} $0 != ""
  ${AndIf} $0 != $INSTDIR
    MessageBox MB_ICONSTOP|MB_OK "请在原目录升级，或先卸载旧版。" /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
  SetOutPath "$INSTDIR"
  ; Stage the payload inside the destination volume before touching an existing EXE.
  GetTempFileName $0 "$INSTDIR"
  ClearErrors
  File /oname=$0 "..\dist\${APP}"
  IfErrors failed
  StrCpy $1 ""
  IfFileExists "$INSTDIR\${APP}" 0 publish
  GetTempFileName $1 "$INSTDIR"
  Delete "$1"
  ClearErrors
  Rename "$INSTDIR\${APP}" "$1"
  IfErrors failed
publish:
  ClearErrors
  Rename "$0" "$INSTDIR\${APP}"
  IfErrors rollback
  WriteUninstaller "$INSTDIR\Uninstall-MicrosoftPinyinAssistant.exe"
  IfErrors rollback_new
  CreateDirectory "$SMPROGRAMS\微软拼音助手"
  CreateShortcut "${LINK}" "$INSTDIR\${APP}"
  WriteRegStr HKCU "${UNKEY}" "DisplayName" "${TITLE}"
  WriteRegStr HKCU "${UNKEY}" "DisplayVersion" "2026.12.23.2"
  WriteRegStr HKCU "${UNKEY}" "DisplayIcon" "$INSTDIR\${APP}"
  WriteRegStr HKCU "${UNKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNKEY}" "UninstallString" '"$INSTDIR\Uninstall-MicrosoftPinyinAssistant.exe"'
  WriteRegDWORD HKCU "${UNKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNKEY}" "NoRepair" 1
  ${If} $1 != ""
    Delete "$1"
  ${EndIf}
  Goto done
rollback_new:
  Delete "$INSTDIR\${APP}"
rollback:
  ${If} $1 != ""
    Rename "$1" "$INSTDIR\${APP}"
  ${EndIf}
failed:
  Delete "$0"
  MessageBox MB_ICONSTOP|MB_OK "无法更新程序。请从托盘退出助手，确认安装目录可写后重试。" /SD IDOK
  SetErrorLevel 1
  Abort
done:
SectionEnd

Section "Uninstall"
  SetRegView 64
  SetShellVarContext current
  ClearErrors
  Delete "$INSTDIR\${APP}"
  IfErrors 0 unregister
  MessageBox MB_ICONSTOP|MB_OK "请先从托盘退出助手，再重新卸载。" /SD IDOK
  SetErrorLevel 1
  Abort
unregister:
  ReadRegStr $0 HKCU "${UNKEY}" "InstallLocation"
  ${If} $0 == $INSTDIR
    Delete "${LINK}"
    RMDir "$SMPROGRAMS\微软拼音助手"
    DeleteRegKey HKCU "${UNKEY}"
  ${EndIf}
  Delete "$INSTDIR\Uninstall-MicrosoftPinyinAssistant.exe"
  RMDir "$INSTDIR"
SectionEnd
