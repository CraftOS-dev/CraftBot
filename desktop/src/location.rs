//! Which CraftBot this app drives.
//!
//! A CraftBot is three paths: the source tree holding `craftbot.py`, the
//! interpreter it runs under, and the state root where `run.py` writes
//! `craftbot.pid`, `.agent-ready` and `ui.json`. They come from, in order:
//!
//! 1. the command line: `--dir`, `--python`, `--state-root`. `craftbot.py
//!    open` passes these when it hands over to the app, so a source checkout
//!    is driven exactly like an installed copy;
//! 2. `desktop.json`, the last location the command line named;
//! 3. `launcher.json`, the record of a copy this app (or the setup window)
//!    installed.
//!
//! None of them: CraftBot is not installed, and the window offers to
//! install it.

use launcher_core::{logger, paths, record::InstallRecord};
use serde::{Deserialize, Serialize};
use std::ffi::OsString;
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Location {
    /// Directory holding run.py and craftbot.py.
    pub dir: PathBuf,
    /// The interpreter every CraftBot process runs under.
    pub python: PathBuf,
    /// Where run.py writes craftbot.pid, .agent-ready and ui.json.
    pub state_root: PathBuf,
    /// The state root was named on the command line and must be passed on
    /// to craftbot.py. Otherwise craftbot.py works it out itself, the same
    /// way [`state_root_for`] does, and older versions are not handed an
    /// argument they do not know.
    #[serde(default)]
    pub explicit_state_root: bool,
}

impl Location {
    /// A copy installed by this app or the setup window.
    pub fn managed() -> Option<Self> {
        InstallRecord::load().map(|rec| Self {
            dir: rec.install_dir,
            python: rec.python,
            state_root: paths::user_data_root(),
            explicit_state_root: false,
        })
    }

    /// The source tree and the interpreter are both still there.
    pub fn is_valid(&self) -> bool {
        self.dir.join("craftbot.py").is_file()
            && self.dir.join("run.py").is_file()
            && self.python.is_file()
    }

    /// Where run.py records the running CraftBot. Releases before 1.4.5
    /// wrote it beside craftbot.py rather than under the state root; read
    /// that one when it is the only one there, or an older install that is
    /// running looks stopped and every Start restarts it.
    pub fn pid_file(&self) -> PathBuf {
        let current = self.state_root.join("craftbot.pid");
        let legacy = self.dir.join("craftbot.pid");
        if !current.is_file() && legacy.is_file() {
            legacy
        } else {
            current
        }
    }

    pub fn ready_file(&self) -> PathBuf {
        self.state_root.join(".agent-ready")
    }

    /// `craftbot.py <command>` arguments for this location.
    pub fn args(&self, command: &[&str]) -> Vec<String> {
        let mut args: Vec<String> = command.iter().map(|s| s.to_string()).collect();
        if self.explicit_state_root {
            args.push(format!("--state-root={}", self.state_root.display()));
        }
        args
    }

    /// The log craftbot.py and run.py write; what "Open log" shows once
    /// CraftBot is installed.
    pub fn log_file(&self) -> PathBuf {
        let log = self.state_root.join("craftbot.log");
        if log.is_file() {
            log
        } else {
            paths::launcher_log()
        }
    }
}

/// What the command line says.
#[derive(Debug, Default, Clone)]
pub struct Args {
    pub dir: Option<PathBuf>,
    pub python: Option<PathBuf>,
    pub state_root: Option<PathBuf>,
    /// Start with the window hidden (in the tray).
    pub hidden: bool,
}

impl Args {
    pub fn parse(args: impl IntoIterator<Item = OsString>) -> Self {
        let mut out = Args::default();
        let mut it = args.into_iter().map(|a| a.to_string_lossy().into_owned());
        while let Some(arg) = it.next() {
            let (name, inline) = match arg.split_once('=') {
                Some((n, v)) if n.starts_with("--") => (n.to_string(), Some(v.to_string())),
                _ => (arg.clone(), None),
            };
            let mut value = || inline.clone().or_else(|| it.next()).map(PathBuf::from);
            match name.as_str() {
                "--dir" => out.dir = value(),
                "--python" => out.python = value(),
                "--state-root" => out.state_root = value(),
                "--hidden" => out.hidden = true,
                _ => {}
            }
        }
        out
    }

    /// The location the command line names, if it names a real one.
    pub fn location(&self) -> Option<Location> {
        let dir = absolute(self.dir.as_ref()?);
        if !dir.join("craftbot.py").is_file() {
            logger::log(&format!("--dir {} holds no craftbot.py", dir.display()));
            return None;
        }
        let (state_root, explicit_state_root) = match &self.state_root {
            Some(root) => (absolute(root), true),
            None => (state_root_for(&dir), false),
        };
        let python = match &self.python {
            Some(p) => absolute(p),
            None => find_python(&state_root)?,
        };
        let loc = Location {
            dir,
            python,
            state_root,
            explicit_state_root,
        };
        if loc.is_valid() {
            Some(loc)
        } else {
            logger::log(&format!("ignoring incomplete location {loc:?}"));
            None
        }
    }
}

/// The location to drive at startup; see the module documentation.
pub fn resolve(args: &Args) -> Option<Location> {
    if let Some(loc) = args.location() {
        remember(&loc);
        return Some(loc);
    }
    if let Some(loc) = remembered().filter(Location::is_valid) {
        return Some(loc);
    }
    Location::managed()
}

/// Remember a location named on the command line, so the app started from
/// its own icon later drives the same CraftBot.
pub fn remember(loc: &Location) {
    let path = remembered_file();
    if let Some(dir) = path.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    match serde_json::to_string_pretty(loc) {
        Ok(text) => {
            if let Err(e) = std::fs::write(&path, text) {
                logger::log(&format!("could not write {}: {e}", path.display()));
            }
        }
        Err(e) => logger::log(&format!("could not save the location: {e}")),
    }
}

/// Forget a remembered location: a fresh install is what to drive now.
pub fn forget() {
    let _ = std::fs::remove_file(remembered_file());
}

fn remembered() -> Option<Location> {
    let text = std::fs::read_to_string(remembered_file()).ok()?;
    serde_json::from_str(&text).ok()
}

fn remembered_file() -> PathBuf {
    paths::user_data_root().join("desktop.json")
}

/// `app.paths.STATE_ROOT` for the tree at `dir`: CRAFTBOT_HOME, else the
/// user data root for an installed copy, else the checkout itself.
fn state_root_for(dir: &Path) -> PathBuf {
    if let Some(home) = paths::home_override() {
        return home;
    }
    let managed = dir.join(paths::MANAGED_MARKER).is_file();
    let checkout = dir.join("install.py").is_file() && dir.join("requirements.txt").is_file();
    if !managed && checkout {
        dir.to_path_buf()
    } else {
        paths::user_data_root()
    }
}

/// The private interpreter install.py provisions under the state root, or
/// the one the setup window downloads.
fn find_python(state_root: &Path) -> Option<PathBuf> {
    let under_root = {
        let base = state_root.join("runtime").join("python").join("python");
        if cfg!(windows) {
            base.join("python.exe")
        } else {
            base.join("bin").join("python3")
        }
    };
    [under_root, paths::python_exe()]
        .into_iter()
        .find(|p| p.is_file())
}

/// `p` made absolute, without resolving it. Not `fs::canonicalize`: on
/// Windows that returns `\\?\C:\…` paths, which would become the working
/// directory, CRAFTBOT_PYTHON and --state-root of every craftbot.py run, and
/// cmd.exe (npm.cmd and the like) refuses such a working directory.
fn absolute(p: &Path) -> PathBuf {
    std::path::absolute(p).unwrap_or_else(|_| p.to_path_buf())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn quiet() {
        launcher_core::logger::silence();
    }

    fn os(args: &[&str]) -> Vec<OsString> {
        args.iter().map(OsString::from).collect()
    }

    #[test]
    fn both_argument_forms_are_read() {
        quiet();
        let a = Args::parse(os(&["--dir", "/a", "--python=/b/python3", "--hidden"]));
        assert_eq!(a.dir, Some(PathBuf::from("/a")));
        assert_eq!(a.python, Some(PathBuf::from("/b/python3")));
        assert!(a.hidden);
        assert_eq!(a.state_root, None);
        let a = Args::parse(os(&["--state-root=/s", "--unknown", "x"]));
        assert_eq!(a.state_root, Some(PathBuf::from("/s")));
    }

    #[test]
    fn a_checkout_keeps_its_state_in_the_checkout() {
        quiet();
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path();
        for f in ["craftbot.py", "run.py", "install.py", "requirements.txt"] {
            std::fs::write(dir.join(f), "").unwrap();
        }
        if paths::home_override().is_none() {
            assert_eq!(state_root_for(dir), dir);
            std::fs::write(dir.join(paths::MANAGED_MARKER), "").unwrap();
            assert_eq!(state_root_for(dir), paths::user_data_root());
        }
    }

    #[test]
    fn the_state_root_is_passed_on_only_when_named() {
        quiet();
        let mut loc = Location {
            dir: "/d".into(),
            python: "/p".into(),
            state_root: "/s".into(),
            explicit_state_root: false,
        };
        assert_eq!(loc.args(&["stop"]), vec!["stop"]);
        loc.explicit_state_root = true;
        assert_eq!(loc.args(&["stop"]), vec!["stop", "--state-root=/s"]);
    }

    #[test]
    fn an_older_install_is_found_by_its_pid_file_beside_craftbot_py() {
        quiet();
        let dir = tempfile::tempdir().unwrap();
        let root = tempfile::tempdir().unwrap();
        let loc = Location {
            dir: dir.path().to_path_buf(),
            python: "/p".into(),
            state_root: root.path().to_path_buf(),
            explicit_state_root: false,
        };
        // Neither: the current place, for run.py to write.
        assert_eq!(loc.pid_file(), root.path().join("craftbot.pid"));
        // Only the old place: read it.
        std::fs::write(dir.path().join("craftbot.pid"), "1").unwrap();
        assert_eq!(loc.pid_file(), dir.path().join("craftbot.pid"));
        // Both: the current one wins.
        std::fs::write(root.path().join("craftbot.pid"), "2").unwrap();
        assert_eq!(loc.pid_file(), root.path().join("craftbot.pid"));
    }

    #[test]
    fn a_location_without_craftbot_is_refused() {
        quiet();
        let tmp = tempfile::tempdir().unwrap();
        let args = Args {
            dir: Some(tmp.path().to_path_buf()),
            ..Args::default()
        };
        assert_eq!(args.location(), None);
    }

    #[test]
    fn paths_are_made_absolute_without_the_verbatim_prefix() {
        let here = absolute(Path::new("."));
        assert!(here.is_absolute());
        assert!(!here.to_string_lossy().starts_with(r"\\?\"));
        let named = absolute(Path::new("some/where"));
        assert!(named.is_absolute());
        assert!(named.ends_with("some/where"));
    }
}
