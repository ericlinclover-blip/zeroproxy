; ZeroProxy NSIS 安装钩子 —— 深链协议 / .zpconnect 关联 / 常驻服务 / 卸载无残留清理。
; 注意: NSIS 注释符是分号, 不是双斜杠 (2026-12-26 CI 实测 // 直接报错)。
;
; 设计:
; - 安装完成 (POSTINSTALL):
;   1. 立刻写入 HKCU\Software\Classes\zeroproxy (含强制命名值 "URL Protocol" = "")
;      及 .zpconnect 文件关联并调用 SHChangeNotify —— 即使安装完未先手动启动客户端,
;      在浏览器点击「一键连接 Windows」也能立即唤起 ZeroProxy.exe;
;   2. 跑 zeroproxy-service.exe install 注册 SYSTEM 常驻服务 (TUN 免弹窗), 拒绝 UAC
;      则优雅降级到系统代理模式。
; - 卸载前 (PREUNINSTALL):
;   1. 调用 ZeroProxy.exe --cleanup-uninstall 还原可能残留的系统代理设置并清理协议/自启;
;   2. 跑 zeroproxy-service.exe uninstall 停服 + 删服;
;   3. 显式删除 HKCU 协议/文件关联/开机自启注册表键并刷新 Shell, 杜绝卸载残留。

!macro NSIS_HOOK_POSTINSTALL
  ; 1. 注册 zeroproxy:// 深链协议 (含强制 "URL Protocol" 命名值) 与 .zpconnect 关联
  WriteRegStr HKCU "Software\Classes\zeroproxy" "" "URL:ZeroProxy Protocol"
  WriteRegStr HKCU "Software\Classes\zeroproxy" "URL Protocol" ""
  WriteRegStr HKCU "Software\Classes\zeroproxy\DefaultIcon" "" '"$INSTDIR\ZeroProxy.exe",0'
  WriteRegStr HKCU "Software\Classes\zeroproxy\shell\open\command" "" '"$INSTDIR\ZeroProxy.exe" "%1"'

  WriteRegStr HKCU "Software\Classes\.zpconnect" "" "ZeroProxy.ConnectFile"
  WriteRegStr HKCU "Software\Classes\ZeroProxy.ConnectFile" "" "ZeroProxy Connect Profile"
  WriteRegStr HKCU "Software\Classes\ZeroProxy.ConnectFile\DefaultIcon" "" '"$INSTDIR\ZeroProxy.exe",0'
  WriteRegStr HKCU "Software\Classes\ZeroProxy.ConnectFile\shell\open\command" "" '"$INSTDIR\ZeroProxy.exe" "%1"'

  ; 立即通知 Windows Shell 与浏览器刷新关联缓存 (SHCNE_ASSOCCHANGED = 0x08000000)
  System::Call 'shell32::SHChangeNotify(i 0x08000000, i 0, p 0, p 0)'

  ; 2. 安装常驻服务 (路径双候选: binaries/ 子目录或平铺到 $INSTDIR)
  IfFileExists "$INSTDIR\binaries\zeroproxy-service.exe" 0 zp_post_flat
  nsExec::ExecToLog '"$INSTDIR\binaries\zeroproxy-service.exe" install'
  Pop $0
  Goto zp_post_end
zp_post_flat:
  IfFileExists "$INSTDIR\zeroproxy-service.exe" 0 zp_post_end
  nsExec::ExecToLog '"$INSTDIR\zeroproxy-service.exe" install'
  Pop $0
zp_post_end:
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  ; 1. 卸载前静默清理: 还原可能残留的 WinINET 系统代理与协议/自启项
  IfFileExists "$INSTDIR\ZeroProxy.exe" 0 zp_pre_svc
  nsExec::ExecToLog '"$INSTDIR\ZeroProxy.exe" --cleanup-uninstall'
  Pop $0
zp_pre_svc:
  ; 2. 停止并卸载常驻服务
  IfFileExists "$INSTDIR\binaries\zeroproxy-service.exe" 0 zp_pre_flat
  nsExec::ExecToLog '"$INSTDIR\binaries\zeroproxy-service.exe" uninstall'
  Pop $0
  Goto zp_pre_reg
zp_pre_flat:
  IfFileExists "$INSTDIR\zeroproxy-service.exe" 0 zp_pre_reg
  nsExec::ExecToLog '"$INSTDIR\zeroproxy-service.exe" uninstall'
  Pop $0
zp_pre_reg:
  ; 3. 显式清除 HKCU 协议 / 文件关联 / 开机自启注册表残留
  DeleteRegKey HKCU "Software\Classes\zeroproxy"
  DeleteRegKey HKCU "Software\Classes\.zpconnect"
  DeleteRegKey HKCU "Software\Classes\ZeroProxy.ConnectFile"
  DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "ZeroProxy"
  System::Call 'shell32::SHChangeNotify(i 0x08000000, i 0, p 0, p 0)'
!macroend
