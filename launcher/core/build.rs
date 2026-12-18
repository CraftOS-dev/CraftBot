//! Build script: pins the CraftBot version into the library. Every binary
//! built on it (the setup window, the desktop app) downloads the release
//! that matches this version.

use std::path::{Path, PathBuf};

fn main() {
    // Resolution order:
    //   1. CRAFTBOT_VERSION in the environment (what release.yml sets from
    //      the git tag, e.g. "1.4.0").
    //   2. A VERSION file at the repository root (a local release build).
    //   3. "latest" — a dev build, which downloads the newest release.
    let version = std::env::var("CRAFTBOT_VERSION")
        .ok()
        .map(|v| v.trim().trim_start_matches('v').to_string())
        .filter(|v| !v.is_empty())
        .or_else(|| {
            std::fs::read_to_string(repo_root().join("VERSION"))
                .ok()
                .map(|v| v.trim().trim_start_matches('v').to_string())
                .filter(|v| !v.is_empty())
        })
        .unwrap_or_else(|| "latest".to_string());
    println!("cargo:rustc-env=CRAFTBOT_VERSION={version}");
    println!("cargo:rerun-if-env-changed=CRAFTBOT_VERSION");
    println!(
        "cargo:rerun-if-changed={}",
        repo_root().join("VERSION").display()
    );
}

/// The CraftBot repository root: this crate lives in `<repo>/launcher/core/`.
fn repo_root() -> PathBuf {
    let manifest = std::env::var("CARGO_MANIFEST_DIR").expect("CARGO_MANIFEST_DIR");
    Path::new(&manifest)
        .ancestors()
        .nth(2)
        .map(Path::to_path_buf)
        .unwrap_or_else(|| PathBuf::from(&manifest))
}
