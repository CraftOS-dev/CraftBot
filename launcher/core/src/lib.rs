//! The part of the CraftBot launcher that has no window: getting a source
//! tree and an interpreter onto the disk, running `craftbot.py`, and telling
//! whether CraftBot is installed, starting or running.
//!
//! Two programs are built on it: the setup window (`launcher/`, Slint) and
//! the desktop app (`desktop/`, Tauri). Neither reimplements what
//! `install.py` and `run.py` do; see `install` and `craftbot`.

pub mod craftbot;
pub mod download;
pub mod install;
pub mod logger;
pub mod paths;
pub mod payload;
pub mod preflight;
pub mod proxy;
pub mod python;
pub mod record;
pub mod state;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn elide_keeps_both_ends() {
        let p = "C:\\Users\\someone\\AppData\\Local\\Programs\\CraftBot";
        let e = paths::elide(p, 20);
        assert!(e.starts_with("C:\\Users"));
        assert!(e.ends_with("CraftBot"));
        assert!(e.contains("..."));
        assert_eq!(paths::elide("short", 20), "short");
    }

    #[test]
    fn ansi_is_stripped() {
        assert_eq!(
            logger::strip_ansi("\x1b[38;2;255;79;24m▸\x1b[0m hi"),
            "▸ hi"
        );
    }

    #[test]
    fn meaningful_lines() {
        assert_eq!(craftbot::meaningful("═══════════"), None);
        assert_eq!(craftbot::meaningful("  "), None);
        assert_eq!(
            craftbot::meaningful("  ▸ STEP 1/3  Installing dependencies"),
            Some("STEP 1/3  Installing dependencies".into())
        );
    }

    #[test]
    fn extract_handles_wrapper_dir() {
        let tmp =
            std::env::temp_dir().join(format!("craftbot-launcher-test-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&tmp);
        std::fs::create_dir_all(&tmp).unwrap();
        let zip_path = tmp.join("src.zip");
        {
            let f = std::fs::File::create(&zip_path).unwrap();
            let mut w = zip::ZipWriter::new(f);
            let opts = zip::write::SimpleFileOptions::default();
            w.start_file("CraftBot-1.0/run.py", opts).unwrap();
            std::io::Write::write_all(&mut w, b"print('hi')\n").unwrap();
            w.start_file("CraftBot-1.0/app/__init__.py", opts).unwrap();
            w.finish().unwrap();
        }
        let target = tmp.join("install");
        let root = payload::extract(&zip_path, &target).unwrap();
        assert!(root.join("run.py").is_file());
        assert!(root.ends_with("CraftBot-1.0"));
        payload::mark_managed(&root).unwrap();
        assert!(root.join(paths::MANAGED_MARKER).is_file());
        let _ = std::fs::remove_dir_all(&tmp);
    }

    #[test]
    fn version_is_baked_in() {
        assert!(!payload::VERSION.is_empty());
        assert!(payload::download_url().contains("CraftBot-src.zip"));
    }
}
