//! "Show it a part of the screen": the system's own tool marks the part and
//! this program hands the picture to the page. Nothing is taken without
//! that: there is no other way in here to see the screen.

/// A PNG, or None when the user marked nothing or there is no such tool.
pub fn take() -> Option<Vec<u8>> {
    imp::take()
}

#[cfg(windows)]
mod imp {
    use std::time::{Duration, Instant};
    use windows_sys::Win32::Foundation::CloseHandle;
    use windows_sys::Win32::System::DataExchange::GetClipboardSequenceNumber;
    use windows_sys::Win32::System::Threading::{
        OpenProcess, QueryFullProcessImageNameW, PROCESS_QUERY_LIMITED_INFORMATION,
    };
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetForegroundWindow, GetWindowThreadProcessId,
    };

    const LIMIT: Duration = Duration::from_secs(90);
    const LOOK_EVERY: Duration = Duration::from_millis(100);
    /// The tool's screen comes within this, also the first time.
    const COMES: Duration = Duration::from_secs(10);
    /// Once it closed, the picture is on the clipboard within this. If not, the
    /// user marked nothing.
    const AFTER: Duration = Duration::from_secs(2);
    /// The programs that draw that screen, on Windows 10 and 11.
    const TOOLS: [&str; 3] = ["screenclippinghost", "snippingtool", "screensketch"];

    fn is_tool(program: &str) -> bool {
        let program = program.to_lowercase();
        let name = program.rsplit('\\').next().unwrap_or_default();
        TOOLS.iter().any(|tool| name.starts_with(tool))
    }

    fn tool_in_front() -> bool {
        // SAFETY: plain queries; the handle is ours and closed, and `path` is
        // as long as `len` says.
        unsafe {
            let mut pid = 0;
            GetWindowThreadProcessId(GetForegroundWindow(), &mut pid);
            let process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
            if process.is_null() {
                return false;
            }
            let mut path = [0u16; 512];
            let mut len = path.len() as u32;
            let ok = QueryFullProcessImageNameW(process, 0, path.as_mut_ptr(), &mut len);
            CloseHandle(process);
            ok != 0 && is_tool(&String::from_utf16_lossy(&path[..len as usize]))
        }
    }

    #[derive(Debug, PartialEq)]
    enum Now {
        /// The tool's screen is not there yet.
        Waits,
        /// A picture on the clipboard now is the one the user marked.
        Marks,
        Over,
    }

    /// Follows the tool's screen, from when it comes until it has closed.
    #[derive(Default)]
    struct Marking {
        came: bool,
        closed: Option<Duration>,
    }

    impl Marking {
        fn see(&mut self, in_front: bool, at: Duration) -> Now {
            if in_front {
                (self.came, self.closed) = (true, None);
            } else if self.came {
                self.closed.get_or_insert(at);
            }
            match self.closed {
                Some(closed) if at - closed > AFTER => Now::Over,
                None if !self.came && at > COMES => Now::Over,
                None if !self.came => Now::Waits,
                _ => Now::Marks,
            }
        }
    }

    /// The Snipping Tool puts the marked part on the clipboard, as with
    /// Win+Shift+S. What another program puts there, before or after, is not
    /// the user's answer.
    pub fn take() -> Option<Vec<u8>> {
        // SAFETY: a plain query.
        let mut before = unsafe { GetClipboardSequenceNumber() };
        std::process::Command::new("explorer.exe")
            .arg("ms-screenclip:")
            .spawn()
            .ok()?;
        let (started, mut marking) = (Instant::now(), Marking::default());
        while started.elapsed() < LIMIT {
            std::thread::sleep(LOOK_EVERY);
            let now = marking.see(tool_in_front(), started.elapsed());
            if now == Now::Over {
                return None;
            }
            // SAFETY: a plain query.
            let clipboard = unsafe { GetClipboardSequenceNumber() };
            if clipboard == before {
                continue;
            }
            before = clipboard;
            if now == Now::Waits {
                continue;
            }
            // The tool writes several formats; the last one may be a moment away.
            std::thread::sleep(Duration::from_millis(150));
            if let Ok(image) = arboard::Clipboard::new().and_then(|mut c| c.get_image()) {
                return png(&image.bytes, image.width as u32, image.height as u32);
            }
        }
        None
    }

    fn png(rgba: &[u8], width: u32, height: u32) -> Option<Vec<u8>> {
        let mut out = Vec::new();
        let mut encoder = png::Encoder::new(&mut out, width, height);
        encoder.set_color(png::ColorType::Rgba);
        encoder.set_depth(png::BitDepth::Eight);
        encoder.write_header().ok()?.write_image_data(rgba).ok()?;
        Some(out)
    }

    #[cfg(test)]
    mod tests {
        use super::{is_tool, Marking, Now};
        use std::time::Duration;

        #[test]
        fn it_is_over_soon_after_the_tool_closed_and_not_before() {
            let at = Duration::from_millis;
            let mut marking = Marking::default();
            assert_eq!(marking.see(false, at(400)), Now::Waits);
            assert_eq!(marking.see(true, at(900)), Now::Marks);
            // The user takes their time.
            assert_eq!(marking.see(true, at(60_000)), Now::Marks);
            // Closed: the picture may be a moment away, and then nothing comes.
            assert_eq!(marking.see(false, at(60_100)), Now::Marks);
            assert_eq!(marking.see(false, at(61_500)), Now::Marks);
            assert_eq!(marking.see(false, at(62_200)), Now::Over);
        }

        #[test]
        fn a_tool_that_never_comes_ends_it_too() {
            let mut marking = Marking::default();
            assert_eq!(marking.see(false, Duration::from_secs(9)), Now::Waits);
            assert_eq!(marking.see(false, Duration::from_secs(11)), Now::Over);
        }

        #[test]
        fn the_tool_is_known_by_its_program() {
            assert!(is_tool(r"C:\Windows\SystemApps\X\ScreenClippingHost.exe"));
            assert!(is_tool(r"C:\Program Files\WindowsApps\Y\SnippingTool.exe"));
            assert!(!is_tool(r"C:\SnippingTool\chrome.exe") && !is_tool(""));
        }

        #[test]
        fn a_picture_becomes_a_png() {
            let png = super::png(&[255u8; 2 * 2 * 4], 2, 2).unwrap();
            assert_eq!(&png[..8], b"\x89PNG\r\n\x1a\n");
        }
    }
}

#[cfg(unix)]
mod imp {
    use std::process::Command;

    pub fn take() -> Option<Vec<u8>> {
        let file = std::env::temp_dir().join(format!("craftbot-part-{}.png", std::process::id()));
        let _ = std::fs::remove_file(&file);
        let tools: &[(&str, &[&str])] = if cfg!(target_os = "macos") {
            &[("screencapture", &["-i", "-x"])]
        } else {
            &[
                ("gnome-screenshot", &["-a", "-f"]),
                ("spectacle", &["-r", "-b", "-n", "-o"]),
                ("scrot", &["-s"]),
            ]
        };
        for (tool, args) in tools {
            if Command::new(tool).args(*args).arg(&file).status().is_ok() {
                break;
            }
        }
        let picture = std::fs::read(&file).ok();
        let _ = std::fs::remove_file(&file);
        picture.filter(|p| !p.is_empty())
    }
}
