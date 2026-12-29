fn main() {
    // Every command of the app needs a permission (allow-…), also for the
    // page CraftBot serves: src/window.rs grants them to its origin only.
    let commands = tauri_build::AppManifest::new().commands(&[
        "loaded", "ready", "shapes", "grab", "release", "keyboard", "options", "idle", "snip",
        "leave",
    ]);
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(commands))
        .expect("tauri build");
}
