// ZeroProxy NSIS 安装钩子 —— 常驻服务化 (TUN 免弹窗) 的安装/卸载接线。
//
// 设计:
// - 安装完成 (POSTINSTALL) 跑 `zeroproxy-service.exe install`:
//   注册 SYSTEM 常驻服务 (自动启动 + 失败自动重启)。exe 自带提权逻辑
//   (非管理员 → ShellExecuteW runas 自提权) —— 这是整个生命周期的唯一一次
//   UAC, 之后 TUN 起停全由服务代办, 运行时零弹窗。
// - 用户拒绝 UAC → 安装照常完成, 服务不注册 (优雅降级: 客户端回落子进程
//   模式, 前端据 service_online 禁用 TUN 档位)。注意: 非管理员路径下 exe
//   交棒 (ShellExecuteW runas) 后父进程立即退出, nsExec 看到的退出码来自
//   父进程 (≈0), UAC 子进程的真实安装结果不回流 —— 降级的实际保障在客户端
//   service_online 探测侧, 不在本钩子的退出码。
// - 卸载前 (PREUNINSTALL) 跑 `uninstall`: 停服 + 删服 (此刻文件仍在,
//   exe 还能执行; 非管理员同样自提权, 一次 UAC)。
//
// 路径双候选: Tauri v2 资源解包可能保留 binaries/ 子路径, 也可能拍平到
// $INSTDIR 根 —— 与 locate_binary 的 MAJ-3 双候选同款纪律, 两处都探。
//
// nsExec::ExecToLog 同步等待子进程退出: install 路径有界
// (提权交棒立即返回; 管理员路径 ~1-2s), 不会卡安装界面。

!macro NSIS_HOOK_POSTINSTALL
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
  IfFileExists "$INSTDIR\binaries\zeroproxy-service.exe" 0 zp_pre_flat
  nsExec::ExecToLog '"$INSTDIR\binaries\zeroproxy-service.exe" uninstall'
  Pop $0
  Goto zp_pre_end
zp_pre_flat:
  IfFileExists "$INSTDIR\zeroproxy-service.exe" 0 zp_pre_end
  nsExec::ExecToLog '"$INSTDIR\zeroproxy-service.exe" uninstall'
  Pop $0
zp_pre_end:
!macroend