"""ZeroProxy — 0 配置, 1 行部署的智能科学上网代理面板。."""  # noqa: CPY001, EXE002.

#: 面板版本。**升级检查读的就是这一行** —— 远端那份文件里的这个数字与本地比较, 不更大
#: 就显示"已是最新"、按钮也不会去拉代码 (面板上的「检查更新」走 update.remote_version)。
#: 所以: 改了面板代码就必须动它, 否则用户点多少次都升不上来。
__version__ = "5.8.3"
__mac_app_version__ = "1.3.24"
#: Windows 客户端版本。面板侧声明的「最新 Windows 客户端」版本 —— 心跳按设备 os
#: 下发 mac_app / windows_app 更新提示, /c/windows/app/latest 也读它。
#: 锚点: windows/src-tauri/Cargo.toml [package].version 与 tauri.conf.json version
#: (sync_versions.py --check 守卫; 客户端自报走 CARGO_PKG_VERSION, 同源)。
__windows_app_version__ = "1.0.16"
#: Android 客户端初始版本。新增锚点不 bump 现有面板/Mac/Windows 版本。
__android_app_version__ = "0.1.0"
