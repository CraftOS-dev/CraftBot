//! Build script: compiles the Slint UI and (on Windows) embeds the icon.
//! The CraftBot version is pinned by the core's build script (core/build.rs).

use std::path::Path;

fn main() {
    // ── UI ──────────────────────────────────────────────────────────────
    // One style everywhere. The window is drawn from primitives (rectangles,
    // text, touch areas), so the style only affects the few std-widgets used
    // and the default font; fluent's dark variant is closest to the design.
    let config = slint_build::CompilerConfiguration::new().with_style("fluent-dark".into());
    slint_build::compile_with_config("ui/app.slint", config).expect("Slint UI failed to compile");

    // ── Windows icon ────────────────────────────────────────────────────
    #[cfg(windows)]
    {
        let ico = Path::new("assets/craftbot_logo_1.ico");
        if ico.is_file() {
            let mut res = winresource::WindowsResource::new();
            res.set_icon(ico.to_str().unwrap());
            res.set("ProductName", "CraftBot Setup");
            res.set("FileDescription", "CraftBot Setup");
            res.set("LegalCopyright", "CraftOS");
            if let Err(e) = res.compile() {
                println!("cargo:warning=could not embed the Windows icon: {e}");
            }
        }
    }
    let _ = Path::new("assets");
}
