Unicode true
!include "MUI2.nsh"
!include "x64.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"
!define TITLE "Minecraft 整合包迁移工具"
!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\Dreamtell.MCTool.v6"
Name "${TITLE} v6"
OutFile "MCTool-v6-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\MCTool"
InstallDirRegKey HKCU "${KEY}" "InstallLocation"
RequestExecutionLevel user
SetCompressor zlib
CRCCheck force
ManifestDPIAware true
VIProductVersion "6.0.0.0"
VIAddVersionKey "ProductName" "${TITLE}"
VIAddVersionKey "CompanyName" "Dreamtell"
VIAddVersionKey "FileDescription" "${TITLE} v6 安装程序"
VIAddVersionKey "LegalCopyright" "Copyright (C) 2026 Dreamtell"
VIAddVersionKey "FileVersion" "6.0.0.0"
VIAddVersionKey "ProductVersion" "6.0.0.0"
!define MUI_ICON "MCTool-v6\_internal\1.ico"
!define MUI_UNICON "MCTool-v6\_internal\1.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "安装 ${TITLE} v6"
!define MUI_WELCOMEPAGE_TEXT "本程序只为当前 Windows 用户安装，约需 ${SIZE_MIB} MiB 可用空间。$\r$\n$\r$\n下一步可选择组件和安装位置。完成后，可以从开始菜单启动。$\r$\n$\r$\n如果旧版仍在运行，请先从系统托盘退出。"
!define MUI_FINISHPAGE_RUN "$INSTDIR\app.exe"
!define MUI_FINISHPAGE_RUN_TEXT "启动 ${TITLE}"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!define MUI_DIRECTORYPAGE_TEXT_TOP "点击“浏览”或直接输入安装路径。请选择当前用户可写的新文件夹或空文件夹。升级时请保留原安装位置。"
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE CheckInstallDir
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"
Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "此版本需要 64 位 Windows。" /SD IDOK
    Abort
  ${EndIf}
  SetShellVarContext current
  ; NSIS 可能丢弃指向普通文件的 /D= 并回落到默认目录。静默模式下禁止改装到其他位置。
  ${If} ${Silent}
    System::Call 'kernel32::GetCommandLineW() w.r0'
    ${GetOptions} "$0" "/D=" $1
    ${IfNot} ${Errors}
    ${AndIf} $1 != "$INSTDIR"
    ${AndIf} $1 != "$INSTDIR\"
      Abort
    ${EndIf}
    ClearErrors
  ${EndIf}
FunctionEnd

; 返回目录页时允许重选。静默安装跳过向导，写入前同样需要检查。
Function CheckInstallDir
  StrCmp $INSTDIR "" invalid
  ; GetFullPathName 对尚未创建的目录可能返回空串，不能丢失用户输入。
  GetFullPathName $1 "$INSTDIR"
  StrCmp $1 "" +2
  StrCpy $INSTDIR $1
  System::Call 'shlwapi::PathIsRootW(w "$INSTDIR") i.r0'
  StrCmp $0 1 invalid

  ; 同一账户只有一条卸载记录，不能让旧目录失去卸载入口。
  ReadRegStr $0 HKCU "${KEY}" "InstallLocation"
  StrCmp $0 "" fresh
  IfFileExists "$0\Uninstall.exe" 0 fresh
  StrCmp "$0" "$INSTDIR" writable
  MessageBox MB_ICONEXCLAMATION "已安装到 $0。升级请使用原目录。要更换位置，请先卸载旧版。" /SD IDOK
  Abort

  fresh:
  ClearErrors
  CreateDirectory "$INSTDIR"
  IfErrors invalid
  ${DirState} "$INSTDIR" $1
  StrCmp $1 0 writable
  StrCmp $1 -1 invalid
  MessageBox MB_ICONEXCLAMATION "文件夹中已有其他内容，请选择新的文件夹或空文件夹。$\r$\n$INSTDIR" /SD IDOK
  Abort

  writable:
  ClearErrors
  GetTempFileName $1 "$INSTDIR"
  IfErrors invalid
  Delete "$1"
  IfErrors invalid
  Return

  invalid:
  MessageBox MB_ICONEXCLAMATION "无法使用该安装位置，请选择当前用户可写的文件夹。$\r$\n$INSTDIR" /SD IDOK
  Abort
FunctionEnd
Section "迁移工具和开始菜单快捷方式" MainApp
  SectionIn RO
  Call CheckInstallDir
  SetOutPath "$INSTDIR"
  SetOverwrite on
  File /r "MCTool-v6\*.*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortCut "$SMPROGRAMS\${TITLE}.lnk" "$INSTDIR\app.exe" "" "$INSTDIR\app.exe" 0
  WriteRegStr HKCU "${KEY}" "DisplayName" "${TITLE} v6"
  WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\app.exe,0"
  WriteRegStr HKCU "${KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${KEY}" "DisplayVersion" "6.0.0"
  WriteRegStr HKCU "${KEY}" "Publisher" "Dreamtell"
  WriteRegStr HKCU "${KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${KEY}" "NoRepair" 1
  WriteRegDWORD HKCU "${KEY}" "EstimatedSize" ${SIZE_KIB}
SectionEnd
Section /o "创建桌面快捷方式" DesktopLink
  CreateShortCut "$DESKTOP\${TITLE}.lnk" "$INSTDIR\app.exe" "" "$INSTDIR\app.exe" 0
  WriteRegDWORD HKCU "${KEY}" "DesktopShortcut" 1
SectionEnd
!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${MainApp} "安装应用、运行库、地图色表、示例视频、诊断规则和开始菜单快捷方式。"
  !insertmacro MUI_DESCRIPTION_TEXT ${DesktopLink} "在当前用户的桌面上添加快捷方式。"
!insertmacro MUI_FUNCTION_DESCRIPTION_END
Section "Uninstall"
  SetShellVarContext current
  ReadRegStr $0 HKCU "${KEY}" "InstallLocation"
  StrCmp $0 "$INSTDIR" 0 cancel_uninstall
  ClearErrors
  Delete "$INSTDIR\app.exe"
  IfErrors 0 remove_files
  MessageBox MB_ICONSTOP "请先从托盘退出迁移工具，再重新卸载。" /SD IDOK
  Abort
  remove_files:
  !include "remove_files.nsh"
  ReadRegDWORD $1 HKCU "${KEY}" "DesktopShortcut"
  ${If} $1 == 1
    Delete "$DESKTOP\${TITLE}.lnk"
  ${EndIf}
  Delete "$SMPROGRAMS\${TITLE}.lnk"
  DeleteRegKey HKCU "${KEY}"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  Goto done
  cancel_uninstall:
  Abort
  done:
SectionEnd