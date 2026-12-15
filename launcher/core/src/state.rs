//! What is CraftBot doing right now? Polled about once a second from a
//! worker thread (see main.rs); the window only ever renders the latest
//! snapshot.
//!
//! The rules are the ones the Tk window used, which came from the frozen
//! installer's state machine:
//!
//! * installed: a launcher record exists AND its tree and interpreter do;
//! * running: `<data root>/craftbot.pid` names a live process. run.py
//!   writes that file itself and removes it on exit, so a CraftBot started
//!   at login or from a terminal is seen exactly like one started here;
//! * ready: the agent has written `.agent-ready` for this run. A live PID
//!   is not a usable CraftBot: run.py spends a while initialising, and
//!   offering "Open CraftBot" before the marker exists sends the user to a
//!   tab that cannot serve yet.

use crate::paths;
use crate::record::InstallRecord;
use std::path::Path;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Phase {
    NotInstalled,
    InstalledStopped,
    InstalledStarting,
    InstalledRunning,
}

#[derive(Debug, Clone)]
pub struct Snapshot {
    pub phase: Phase,
    pub pid: Option<u32>,
    pub record: Option<InstallRecord>,
}

pub fn poll() -> Snapshot {
    let record = InstallRecord::load();
    if record.is_none() {
        return Snapshot {
            phase: Phase::NotInstalled,
            pid: None,
            record: None,
        };
    }
    let pid = read_pid(&paths::pid_file());
    let running = pid.map(pid_alive).unwrap_or(false);
    if !running {
        return Snapshot {
            phase: Phase::InstalledStopped,
            pid: None,
            record,
        };
    }
    let ready = paths::agent_ready_file().is_file();
    Snapshot {
        phase: if ready {
            Phase::InstalledRunning
        } else {
            Phase::InstalledStarting
        },
        pid,
        record,
    }
}

/// Either `{"pid": N, ...}` or a bare integer.
pub fn read_pid(path: &Path) -> Option<u32> {
    parse_pid(&std::fs::read_to_string(path).ok()?)
}

fn parse_pid(raw: &str) -> Option<u32> {
    let raw = raw.trim();
    if raw.starts_with('{') {
        let value: serde_json::Value = serde_json::from_str(raw).ok()?;
        return value.get("pid")?.as_u64()?.try_into().ok();
    }
    raw.parse().ok()
}

#[cfg(unix)]
pub fn pid_alive(pid: u32) -> bool {
    // kill(pid, 0): no signal is sent, but the permission and existence
    // checks still run. ESRCH means gone; EPERM means alive but not ours.
    let rc = unsafe { libc::kill(pid as libc::pid_t, 0) };
    if rc == 0 {
        return true;
    }
    std::io::Error::last_os_error().raw_os_error() == Some(libc::EPERM)
}

#[cfg(windows)]
pub fn pid_alive(pid: u32) -> bool {
    use windows_sys::Win32::Foundation::{CloseHandle, STILL_ACTIVE};
    use windows_sys::Win32::System::Threading::{
        GetExitCodeProcess, OpenProcess, PROCESS_QUERY_LIMITED_INFORMATION,
    };
    unsafe {
        let handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
        if handle.is_null() {
            return false;
        }
        let mut code: u32 = 0;
        let ok = GetExitCodeProcess(handle, &mut code);
        CloseHandle(handle);
        ok != 0 && code == STILL_ACTIVE as u32
    }
}

#[cfg(test)]
mod tests {
    use super::parse_pid;

    #[test]
    fn reads_json_and_legacy_pid_files() {
        assert_eq!(
            parse_pid(r#"{"pid": 2244, "started": 1790000000.5}"#),
            Some(2244)
        );
        assert_eq!(parse_pid(r#"{"pid": 2244, "started": null}"#), Some(2244));
        assert_eq!(parse_pid("2244\n"), Some(2244));
        assert_eq!(parse_pid(r#"{"started": 1.0}"#), None);
        assert_eq!(parse_pid("garbage"), None);
    }
}
