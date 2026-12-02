//! The CraftBot this app drives: what it is doing, and the jobs that change
//! that.
//!
//! A poll thread looks at the files run.py writes (craftbot.pid,
//! .agent-ready, ui.json) once a second, whoever started CraftBot: this
//! app, a terminal, or the login item. From that it decides what the window
//! shows:
//!
//! * running and ready: the UI CraftBot serves, at the URL in ui.json;
//! * stopped: the app's own page, which starts CraftBot once per launch
//!   and otherwise offers Start;
//! * not installed: the app's own page, which offers Install.
//!
//! Jobs (install, start, stop, restart) run one at a time on a worker
//! thread. Install is the setup window's own pipeline (launcher-core);
//! everything else is `craftbot.py <command>`, as for the setup window.

use crate::location::Location;
use crate::{shell, tray};
use launcher_core::install::{self, Event, Job};
use launcher_core::{craftbot, download, logger, paths, payload, record::InstallRecord, state};
use serde::Serialize;
use std::path::PathBuf;
use std::sync::mpsc;
use std::sync::Mutex;
use std::time::Duration;
use tauri::{AppHandle, Manager};

/// How many polls in a row CraftBot must be down before the window leaves
/// its UI. A restart from inside CraftBot passes through "stopped" briefly,
/// and the UI reconnects by itself.
const DOWN_POLLS: u32 = 3;

/// How many polls to wait for the UI to answer before showing it anyway.
const UI_WAIT_POLLS: u32 = 60;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Phase {
    NotInstalled,
    Stopped,
    Starting,
    Running,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Task {
    Install,
    Repair,
    Start,
    Stop,
    Restart,
}

impl Task {
    fn is_setup(self) -> bool {
        matches!(self, Task::Install | Task::Repair)
    }

    fn label(self) -> &'static str {
        match self {
            Task::Install => "install",
            Task::Repair => "repair",
            Task::Start => "start",
            Task::Stop => "stop",
            Task::Restart => "restart",
        }
    }
}

/// What the app's page renders.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct View {
    pub phase: Phase,
    pub busy: Option<&'static str>,
    pub status: String,
    /// 0..1 while a download has a known size.
    pub progress: Option<f64>,
    pub error: Option<String>,
    pub details: String,
    pub setup_failed: bool,
    pub install_dir: String,
    pub can_change_dir: bool,
    pub version: String,
}

pub struct Agent {
    inner: Mutex<Inner>,
}

struct Inner {
    location: Option<Location>,
    phase: Phase,
    busy: Option<Task>,
    status: String,
    progress: Option<f64>,
    error: Option<(String, String)>,
    setup_failed: bool,
    target: PathBuf,
    /// The window shows CraftBot's UI (rather than the app's page).
    showing_ui: bool,
    down_polls: u32,
    /// Polls spent waiting for a running CraftBot's UI to answer.
    ui_wait_polls: u32,
    /// Start CraftBot by itself only when the app finds it stopped at launch
    /// (or a second launch names another one). Any later stop was asked
    /// for, so the page offers Start instead of undoing it.
    auto_started: bool,
    /// Opened at login, in the tray: CraftBot's own login item starts the
    /// agent, and the app waits for its window to open before starting it,
    /// so the two never race.
    wait_for_window: bool,
}

enum Action {
    ShowUi(String),
    ShowPage,
    Start,
    Tray(Phase, bool),
}

impl Agent {
    pub fn new(location: Option<Location>, hidden: bool) -> Self {
        let target = InstallRecord::load_any()
            .map(|r| r.install_dir)
            .unwrap_or_else(paths::default_install_dir);
        Self {
            inner: Mutex::new(Inner {
                location,
                phase: Phase::NotInstalled,
                busy: None,
                status: String::new(),
                progress: None,
                error: None,
                setup_failed: false,
                target,
                showing_ui: false,
                down_polls: 0,
                ui_wait_polls: 0,
                auto_started: false,
                wait_for_window: hidden,
            }),
        }
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, Inner> {
        self.inner.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// The window opened: from here on the app starts a stopped CraftBot
    /// as at any launch.
    pub fn window_shown(&self) {
        self.lock().wait_for_window = false;
    }

    pub fn view(&self) -> View {
        let inner = self.lock();
        let status = if inner.busy.is_some() || !inner.status.is_empty() {
            inner.status.clone()
        } else {
            match inner.phase {
                Phase::NotInstalled if inner.setup_failed => "Setup did not finish".into(),
                Phase::NotInstalled => String::new(),
                Phase::Stopped => "Not running".into(),
                Phase::Starting => "Starting CraftBot…".into(),
                Phase::Running => "Running".into(),
            }
        };
        let installed = inner.phase != Phase::NotInstalled;
        View {
            phase: inner.phase,
            busy: inner.busy.map(Task::label),
            status,
            progress: inner.progress,
            error: inner.error.as_ref().map(|(e, _)| e.clone()),
            details: inner
                .error
                .as_ref()
                .map(|(_, d)| d.clone())
                .unwrap_or_default(),
            setup_failed: inner.setup_failed,
            install_dir: inner.target.display().to_string(),
            can_change_dir: !installed && !inner.setup_failed && inner.busy.is_none(),
            version: payload::VERSION.to_string(),
        }
    }

    pub fn location(&self) -> Option<Location> {
        self.lock().location.clone()
    }

    pub fn phase(&self) -> Phase {
        self.lock().phase
    }

    /// Drive another CraftBot, named by a second launch's command line.
    pub fn set_location(&self, loc: Location) {
        let mut inner = self.lock();
        if inner.location.as_ref() != Some(&loc) {
            logger::log(&format!("now driving {}", loc.dir.display()));
            inner.location = Some(loc);
            inner.error = None;
            inner.auto_started = false;
        }
    }

    pub fn set_target(&self, dir: PathBuf) {
        let mut inner = self.lock();
        if inner.busy.is_none() && inner.phase == Phase::NotInstalled {
            inner.target = dir;
        }
    }

    /// The UI's address: ui.json under the state root, written by run.py
    /// once it serves. Its ports move when another program holds 7925/7926.
    pub fn ui_url(&self) -> String {
        self.location()
            .and_then(|loc| paths::ui_url_in(&loc.state_root))
            .unwrap_or_else(|| paths::DEFAULT_BROWSER_URL.to_string())
    }

    pub fn log_file(&self) -> PathBuf {
        let inner = self.lock();
        // During and after a failed setup the launcher log has the story.
        if inner.busy.is_some() || inner.setup_failed || inner.phase == Phase::NotInstalled {
            return paths::launcher_log();
        }
        inner
            .location
            .as_ref()
            .map(Location::log_file)
            .unwrap_or_else(paths::launcher_log)
    }

    /// One poll: read the state, decide what the window and tray show.
    fn tick(&self) -> Vec<Action> {
        let location = self.location();
        let phase = probe(location.as_ref());
        let url = location
            .as_ref()
            .and_then(|l| paths::ui_url_in(&l.state_root))
            .unwrap_or_else(|| paths::DEFAULT_BROWSER_URL.to_string());
        // .agent-ready can come before the backend answers the UI, most of
        // all on a first start: a UI shown then gives up waiting and asks
        // the user to retry. Ask the same thing the UI asks first, and only
        // while there is a UI to show; outside the lock, as it waits.
        let needs_ui = phase == Phase::Running && !self.lock().showing_ui;
        let answers = needs_ui && ui_answers(&url);
        let mut inner = self.lock();
        let mut actions = Vec::new();
        let changed = inner.phase != phase;
        inner.phase = phase;
        match phase {
            Phase::Running => {
                inner.down_polls = 0;
                // Found running: a later stop is someone's choice (the tray,
                // a terminal) and is not undone here.
                inner.auto_started = true;
                if !inner.showing_ui && inner.busy.is_none() {
                    inner.ui_wait_polls += 1;
                    // Never hold the UI back for good: an older CraftBot may
                    // not serve this endpoint at all.
                    if answers || inner.ui_wait_polls >= UI_WAIT_POLLS {
                        if !answers {
                            logger::log("the UI did not answer in time; showing it anyway");
                        }
                        inner.showing_ui = true;
                        inner.ui_wait_polls = 0;
                        inner.error = None;
                        inner.status.clear();
                        actions.push(Action::ShowUi(url));
                    }
                }
            }
            Phase::Starting => {
                inner.down_polls = 0;
                inner.ui_wait_polls = 0;
                inner.auto_started = true;
            }
            Phase::Stopped | Phase::NotInstalled => {
                if inner.showing_ui && inner.busy.is_none() {
                    inner.down_polls += 1;
                    if inner.down_polls >= DOWN_POLLS {
                        inner.showing_ui = false;
                        inner.down_polls = 0;
                        actions.push(Action::ShowPage);
                    }
                }
                if phase == Phase::Stopped
                    && !inner.auto_started
                    && !inner.wait_for_window
                    && inner.busy.is_none()
                    && inner.error.is_none()
                {
                    inner.auto_started = true;
                    actions.push(Action::Start);
                }
            }
        }
        if changed {
            logger::log(&format!("CraftBot is {phase:?}"));
        }
        actions.push(Action::Tray(phase, inner.busy.is_some()));
        actions
    }

    fn begin(&self, task: Task) -> Result<(), String> {
        let mut inner = self.lock();
        if inner.busy.is_some() {
            return Err("Busy".into());
        }
        inner.busy = Some(task);
        inner.error = None;
        inner.progress = None;
        inner.status = match task {
            Task::Install | Task::Repair => "Preparing…".into(),
            Task::Start => "Starting CraftBot…".into(),
            Task::Stop => "Stopping CraftBot…".into(),
            Task::Restart => "Restarting CraftBot…".into(),
        };
        if matches!(task, Task::Start | Task::Restart) {
            inner.auto_started = true;
        }
        Ok(())
    }

    fn finish(&self, task: Task, result: Result<(), String>) {
        let mut inner = self.lock();
        inner.busy = None;
        inner.progress = None;
        inner.status.clear();
        let setup = task.is_setup();
        match result {
            Ok(()) => {
                if !setup {
                    logger::log(&format!("job {} finished", task.label()));
                }
                if setup {
                    inner.setup_failed = false;
                    inner.location = Location::managed();
                    // craftbot.py install has already started it.
                    inner.auto_started = true;
                }
            }
            Err(e) => {
                if !setup {
                    logger::log(&format!("job {} FAILED: {e}", task.label()));
                }
                let mut lines = e.lines();
                let first = lines.next().unwrap_or("Something went wrong").to_string();
                let rest = lines.collect::<Vec<_>>().join("\n");
                inner.error = Some((first, rest));
                if setup {
                    inner.setup_failed = true;
                }
            }
        }
    }

    fn set_status(&self, text: String) {
        let mut inner = self.lock();
        inner.status = text;
    }

    fn set_progress(&self, read: u64, total: Option<u64>) {
        let mut inner = self.lock();
        match total {
            Some(t) if t > 0 => {
                inner.progress = Some((read as f64 / t as f64).clamp(0.0, 1.0));
                inner.status = format!(
                    "Downloading… {} of {} MB",
                    download::mb(read),
                    download::mb(t)
                );
            }
            _ => {
                inner.progress = None;
                inner.status = format!("Downloading… {} MB", download::mb(read));
            }
        }
    }
}

/// What run.py's files say about the CraftBot at `location`.
fn probe(location: Option<&Location>) -> Phase {
    let Some(loc) = location.filter(|l| l.is_valid()) else {
        return Phase::NotInstalled;
    };
    let running = state::read_pid(&loc.pid_file())
        .map(state::pid_alive)
        .unwrap_or(false);
    if !running {
        Phase::Stopped
    } else if loc.ready_file().is_file() {
        Phase::Running
    } else {
        Phase::Starting
    }
}

/// Whether the UI at `url` can reach its backend: the session token it
/// fetches before connecting answers 200. A plain HTTP/1.1 request over
/// loopback, so nothing beyond std is needed.
fn ui_answers(url: &str) -> bool {
    use std::io::{Read, Write};
    use std::net::{TcpStream, ToSocketAddrs};
    let Some(host_port) = url
        .strip_prefix("http://")
        .map(|rest| rest.split('/').next().unwrap_or(rest))
    else {
        return false;
    };
    let Some(addr) = host_port
        .to_socket_addrs()
        .ok()
        .and_then(|mut addrs| addrs.next())
    else {
        return false;
    };
    let timeout = Duration::from_millis(800);
    let Ok(mut stream) = TcpStream::connect_timeout(&addr, timeout) else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(timeout));
    let _ = stream.set_write_timeout(Some(timeout));
    let request = format!(
        "GET /api/session-token HTTP/1.1\r\nHost: {host_port}\r\nConnection: close\r\n\r\n"
    );
    if stream.write_all(request.as_bytes()).is_err() {
        return false;
    }
    let mut head = [0u8; 16];
    let Ok(n) = stream.read(&mut head) else {
        return false;
    };
    status_is_ok(&head[..n])
}

/// "HTTP/1.1 200 …"
fn status_is_ok(head: &[u8]) -> bool {
    std::str::from_utf8(head)
        .ok()
        .and_then(|s| s.split_whitespace().nth(1))
        == Some("200")
}

/// Start the poll thread.
pub fn spawn(app: AppHandle) {
    std::thread::Builder::new()
        .name("state-poll".into())
        .spawn(move || loop {
            let actions = app.state::<Agent>().tick();
            for action in actions {
                match action {
                    Action::ShowUi(url) => shell::show_ui(&app, &url),
                    Action::ShowPage => shell::show_page(&app),
                    Action::Start => run(&app, Task::Start),
                    Action::Tray(phase, busy) => tray::update(&app, phase, busy),
                }
            }
            std::thread::sleep(Duration::from_secs(1));
        })
        .expect("spawn poll thread");
}

/// Run a job on a worker thread. Does nothing while another one runs.
pub fn run(app: &AppHandle, task: Task) {
    let agent = app.state::<Agent>();
    if agent.begin(task).is_err() {
        return;
    }
    // Install and repair log their own start and end (launcher-core).
    if !task.is_setup() {
        logger::log(&format!("job {} started", task.label()));
    }
    tray::update(app, agent.phase(), true);
    let app = app.clone();
    std::thread::Builder::new()
        .name(format!("job-{}", task.label()))
        .spawn(move || {
            let agent = app.state::<Agent>();
            let result = match task {
                Task::Install | Task::Repair => setup(&agent, task),
                Task::Start => craftbot_py(&agent, &["start", "--no-open-browser"], "start"),
                Task::Stop => craftbot_py(&agent, &["stop"], "stop"),
                Task::Restart => craftbot_py(&agent, &["stop"], "stop")
                    .and_then(|()| craftbot_py(&agent, &["start", "--no-open-browser"], "start")),
            };
            agent.finish(task, result);
            tray::update(&app, agent.phase(), false);
        })
        .expect("spawn job thread");
}

/// Install or repair: the setup window's own pipeline.
fn setup(agent: &Agent, task: Task) -> Result<(), String> {
    let target = agent.lock().target.clone();
    let job = match task {
        Task::Repair => Job::Repair { target },
        _ => Job::Install { target },
    };
    let (tx, rx) = mpsc::channel::<Event>();
    let worker = std::thread::spawn(move || install::run(job, tx));
    let mut result = Err("Setup ended unexpectedly".to_string());
    for event in rx {
        match event {
            // The commands setup echoes ("$ /path/to/python -m …") say
            // nothing to a person; the step names around them do.
            Event::Status(text) if text.starts_with("$ ") => {}
            Event::Status(text) => agent.set_status(text),
            Event::Progress { read, total } => agent.set_progress(read, total),
            Event::Working => agent.lock().progress = None,
            Event::Finished(r) => result = r,
        }
    }
    let _ = worker.join();
    if result.is_ok() {
        // A copy installed here is what to drive from now on, not a
        // location an earlier `craftbot.py open` named.
        crate::location::forget();
    }
    result
}

/// `craftbot.py <args>` for the current location, its output as status.
fn craftbot_py(agent: &Agent, args: &[&str], what: &str) -> Result<(), String> {
    let loc = agent
        .location()
        .filter(Location::is_valid)
        .ok_or("CraftBot is not installed")?;
    let args = loc.args(args);
    let args: Vec<&str> = args.iter().map(String::as_str).collect();
    let mut on_line = |line: &str| {
        if let Some(text) = craftbot::meaningful(line).filter(|t| !t.starts_with("$ ")) {
            agent.set_status(text);
        }
    };
    let outcome = craftbot::run(&loc.python, &loc.dir, &args, &mut on_line)?;
    if outcome.code == 0 {
        return Ok(());
    }
    let mut text = format!("CraftBot did not {what} (exit {}).", outcome.code);
    for line in outcome.tail {
        text.push('\n');
        text.push_str(&line);
    }
    Err(text)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_200_counts_as_answering() {
        assert!(status_is_ok(b"HTTP/1.1 200 OK\r\n"));
        assert!(!status_is_ok(b"HTTP/1.1 502 Bad"));
        assert!(!status_is_ok(b""));
    }

    #[test]
    fn nothing_listening_is_not_answering() {
        let port = std::net::TcpListener::bind("127.0.0.1:0")
            .unwrap()
            .local_addr()
            .unwrap()
            .port();
        // The listener above is dropped: nothing is on that port now.
        assert!(!ui_answers(&format!("http://127.0.0.1:{port}")));
        assert!(!ui_answers("https://localhost:7925"));
    }
}
