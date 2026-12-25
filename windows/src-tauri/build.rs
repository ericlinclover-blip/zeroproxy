fn main() {
    // 鸡生蛋问题 (run 51814182481 教训): 服务 exe 本身就是本 crate 的构建产物,
    // 而 tauri-build 在编译前校验 tauri.conf.json 全部 resources 的存在性 ——
    // CI 全新 runner 上第一次编译 (cargo build --bin zeroproxy-service /
    // cargo test / tauri build) 时 binaries\zeroproxy-service.exe 尚未 stage,
    // build script 直接失败 ("resource path ... doesn't exist")。
    // 本地开发机因 build-script 指纹缓存从未触发校验, 掩盖了这一点。
    //
    // 修法: 缺则补空占位文件, 过存在性校验; 打包流程在 tauri build 之前的
    // stage 步骤会用真 exe 覆盖占位。只补缺失、不碰已有文件 (真产物优先)。
    // build script 的工作目录 = crate 根 (tauri.conf.json 所在处), 与
    // tauri-build 解析 resources 的基准一致。
    let placeholder = std::path::Path::new("binaries").join("zeroproxy-service.exe");
    if !placeholder.exists() {
        if let Some(parent) = placeholder.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        let _ = std::fs::write(&placeholder, []);
    }
    tauri_build::build()
}