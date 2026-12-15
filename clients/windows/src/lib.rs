//! Freefall client for Windows.
//!
//! The session, protocol, safety and privacy rules come from
//! `freefall-client-core`. This crate adds the Windows backends:
//!
//! - capture: Windows.Graphics.Capture. Full screen (the default): one
//!   monitor item. Private mode (opt-in): one item per top-level window of
//!   the bound process (pid plus creation time), composited on black; no
//!   window, no frame ([`frame`], [`winlist`], `win::capture`).
//! - accessibility: UI Automation, one cache request on the target's own
//!   windows; password fields are never read ([`uia`], `win::ax`).
//! - input: UIA patterns (Invoke, Toggle, Select, Value, SetFocus) for
//!   element lines and posted window messages for raw lines in background
//!   mode, never moving the pointer ([`background`]); SendInput tagged with
//!   EVENT_TAG only in drive mode, refused while a modifier is held ([`keys`]).
//! - user monitor: low-level keyboard and mouse hooks; Esc twice stops
//!   everything, user input takes over ([`hooks`], `win::monitor`).
//!
//! Everything that decides something is OS-neutral and tested on any OS.
//! The `win` module only calls the Windows APIs and is compiled on Windows
//! (checked from a Mac with `make check-windows`).

pub mod background;
pub mod frame;
pub mod hooks;
pub mod keys;
pub mod launcher;
pub mod uia;
pub mod winlist;

#[cfg(windows)]
pub mod win;

use freefall_client_core::backend::Backends;
use freefall_client_core::bridge;
use freefall_client_core::fakes;
use freefall_client_core::runner::{self, Args, FAKE_TARGET, RunHooks};

pub const CLIENT_NAME: &str = "freefall-windows/0.1";

/// Shown before the first frame: what is shared, with whom, and how to stop.
pub fn disclosure(a: &Args) -> String {
    let what = match &a.private {
        Some(name) => format!("only the windows of {name} (Private mode)"),
        None => "your full screen (display 1)".into(),
    };
    format!(
        "Freefall is sharing {what} with the brain at {} until this run ends. \
         Windows draws a yellow border around what is shared. Press Esc twice to stop everything. \
         Esc twice may not reach Freefall while a window running as administrator has focus; \
         click another window first, or close this terminal to stop.",
        a.brain
    )
}

/// The binary: `--list-windows` prints visible windows JSON, `--stdio` runs the
/// interactive desktop companion bridge, `--fake` runs the fake backends on any OS,
/// otherwise the real Windows CLI backends.
pub fn main() -> i32 {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.len() == 1 && args[0] == "--list-windows" {
        return list_windows_cmd();
    }
    if args.len() == 1 && args[0] == "--stdio" {
        return bridge::run_stdio(CLIENT_NAME, disclosure, real_for_stdio);
    }
    let a = match runner::parse_args(&args) {
        Ok(a) => a,
        Err(e) => {
            eprintln!("{e}");
            return 2;
        }
    };
    let result = if a.fake {
        let backends = fakes::backends(a.private.as_ref().map(|_| FAKE_TARGET)).0;
        runner::run(CLIENT_NAME, &a, backends)
    } else {
        eprintln!("{}", disclosure(&a));
        real(&a)
    };
    match result {
        Ok(lines) => {
            for l in lines {
                println!("{l}");
            }
            0
        }
        Err(e) => {
            eprintln!("error: {e}");
            1
        }
    }
}

#[cfg(windows)]
fn list_windows_cmd() -> i32 {
    if let Err(e) = win::init() {
        eprintln!("error: {e}");
        return 1;
    }
    println!("{}", bridge::format_windows_json(&win::probe::list_windows()));
    0
}

#[cfg(not(windows))]
fn list_windows_cmd() -> i32 {
    println!("[]");
    0
}

#[cfg(windows)]
fn real_for_stdio(private: Option<&str>) -> Result<(Backends, RunHooks), String> {
    win::init()?;
    let target = private.map(win::find_target).transpose()?;
    let backends = win::backends(target)?;
    let monitor = win::monitor::Monitor::start()?;
    let hooks = RunHooks {
        target: target.unwrap_or(FAKE_TARGET),
        user_events: Box::new(move || monitor.drain()),
    };
    Ok((backends, hooks))
}

#[cfg(not(windows))]
fn real_for_stdio(_private: Option<&str>) -> Result<(Backends, RunHooks), String> {
    Err("the real Windows backends run on Windows only; use fake=true in --stdio here".into())
}

#[cfg(windows)]
fn real(a: &Args) -> Result<Vec<String>, String> {
    win::init()?;
    let target = a.private.as_deref().map(win::find_target).transpose()?;
    let backends = win::backends(target)?;
    let monitor = win::monitor::Monitor::start()?;
    let hooks = RunHooks {
        // Unused without --private (full screen binds nothing).
        target: target.unwrap_or(FAKE_TARGET),
        // The session owns the monitor; the hooks come off when it ends.
        user_events: Box::new(move || monitor.drain()),
    };
    runner::run_with(CLIENT_NAME, a, backends, hooks)
}

#[cfg(not(windows))]
fn real(_: &Args) -> Result<Vec<String>, String> {
    let _ = RunHooks {
        target: FAKE_TARGET,
        user_events: Box::new(Vec::new),
    };
    Err("the real Windows backends run on Windows only; use --fake here".into())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_disclosure_names_what_is_shared() {
        let full = runner::parse_args(&["--fake".to_string()]).unwrap();
        assert!(disclosure(&full).contains("full screen"));
        assert!(disclosure(&full).contains("Esc twice"));
        assert!(
            disclosure(&full).contains("running as administrator has focus"),
            "the hooks' known gap is said"
        );
        let private = runner::parse_args(&["--private".to_string(), "notepad".to_string()]).unwrap();
        assert!(disclosure(&private).contains("only the windows of notepad"));
    }

    #[test]
    fn real_backends_say_where_they_run() {
        #[cfg(not(windows))]
        assert!(
            real(&runner::parse_args(&[]).unwrap())
                .unwrap_err()
                .contains("Windows only")
        );
    }
}
