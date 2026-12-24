fn main() {
    // 资源目录在首次 Nuitka 打包前可能还不存在；tauri-build 会检查 resources 路径
    let _ = std::fs::create_dir_all("../src-python/dist/runtime");
    tauri_build::build()
}