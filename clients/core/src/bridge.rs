//! Interactive JSON-lines `--stdio` bridge and window-list helpers shared by
//! desktop companion apps (Windows / Linux).

use std::cell::RefCell;
use std::collections::VecDeque;
use std::io::{self, BufRead, Write};
use std::rc::Rc;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

use crate::backend::Backends;
use crate::fakes;
use crate::privacy::CaptureScope;
use crate::protocol::{ConfirmRequest, DEFAULT_BRAIN_URL, Mode};
use crate::runner::{Args, FAKE_TARGET, RunHooks};
use crate::session::{Client, ClientConfig, SessionEvent};
use crate::transport::WsTransport;

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct WindowEntry {
    pub pid: u32,
    pub exe: String,
    pub title: String,
    pub hwnd: isize,
    pub rect: [i64; 4],
}

pub fn format_windows_json(items: &[WindowEntry]) -> String {
    serde_json::to_string(items).unwrap_or_else(|_| "[]".into())
}

#[derive(Debug, Clone, Deserialize, PartialEq)]
#[serde(tag = "cmd", rename_all = "snake_case")]
pub enum StdioCommand {
    Start {
        #[serde(default = "default_brain")]
        brain: String,
        #[serde(default = "default_mode")]
        mode: String,
        #[serde(default)]
        drive_consent: bool,
        #[serde(default)]
        private: Option<String>,
        #[serde(default = "default_true")]
        enable_draw: bool,
        #[serde(default)]
        fake: bool,
    },
    SendText {
        text: String,
    },
    SendAudio {
        pcm_b64: String,
    },
    ConfirmReply {
        confirm_id: String,
        approved: bool,
    },
    ClearDrawings,
    Stop,
}

fn default_brain() -> String {
    DEFAULT_BRAIN_URL.into()
}

fn default_mode() -> String {
    "dry-run".into()
}

fn default_true() -> bool {
    true
}

fn emit_json(v: &Value) {
    let mut out = io::stdout().lock();
    let _ = serde_json::to_writer(&mut out, v);
    let _ = out.write_all(b"\n");
    let _ = out.flush();
}

/// Upper bound on a single `--stdio` base64 audio payload (32 MiB encoded,
/// ~8.5 minutes of 24 kHz mono PCM16).
pub const MAX_AUDIO_B64_LEN: usize = 32 * 1024 * 1024;

/// Pure-Rust RFC 4648 base64 decoder (ignores ASCII whitespace).
pub fn decode_base64(input: &str) -> Result<Vec<u8>, String> {
    if input.len() > MAX_AUDIO_B64_LEN {
        return Err("audio payload too large".into());
    }
    let bytes: Vec<u8> = input.bytes().filter(|b| !b.is_ascii_whitespace()).collect();
    if bytes.is_empty() {
        return Ok(Vec::new());
    }
    if !bytes.len().is_multiple_of(4) {
        return Err("invalid base64 length".into());
    }
    let val = |b: u8| -> Result<u8, String> {
        match b {
            b'A'..=b'Z' => Ok(b - b'A'),
            b'a'..=b'z' => Ok(b - b'a' + 26),
            b'0'..=b'9' => Ok(b - b'0' + 52),
            b'+' => Ok(62),
            b'/' => Ok(63),
            _ => Err(format!("invalid base64 byte {b}")),
        }
    };
    let mut out = Vec::with_capacity(bytes.len() / 4 * 3);
    for chunk in bytes.chunks_exact(4) {
        let pad = chunk.iter().rev().take_while(|&&b| b == b'=').count();
        if pad > 2 || (chunk[2] == b'=' && chunk[3] != b'=') {
            return Err("invalid base64 padding".into());
        }
        let a = val(chunk[0])? as u32;
        let b = val(chunk[1])? as u32;
        let c = if chunk[2] == b'=' { 0 } else { val(chunk[2])? as u32 };
        let d = if chunk[3] == b'=' { 0 } else { val(chunk[3])? as u32 };
        let triple = (a << 18) | (b << 12) | (c << 6) | d;
        out.push(((triple >> 16) & 0xFF) as u8);
        if pad < 2 {
            out.push(((triple >> 8) & 0xFF) as u8);
        }
        if pad < 1 {
            out.push((triple & 0xFF) as u8);
        }
    }
    Ok(out)
}

fn spawn_stdin_reader(stop: Arc<AtomicBool>) -> mpsc::Receiver<Option<Result<StdioCommand, String>>> {
    let (tx, rx) = mpsc::channel();
    std::thread::Builder::new()
        .name("freefall-stdio-in".into())
        .spawn(move || {
            let stdin = io::stdin();
            for line in stdin.lock().lines() {
                match line {
                    Ok(raw) => {
                        let trimmed = raw.trim();
                        if trimmed.is_empty() {
                            continue;
                        }
                        let parsed = serde_json::from_str::<StdioCommand>(trimmed)
                            .map_err(|e| format!("bad stdio command: {e}"));
                        // A Stop must break a running `wait` even though this
                        // reader, not the session loop, sees the line first.
                        if matches!(&parsed, Ok(StdioCommand::Stop)) {
                            stop.store(true, Ordering::Relaxed);
                        }
                        if tx.send(Some(parsed)).is_err() {
                            break;
                        }
                    }
                    Err(_) => break,
                }
            }
            // stdin closed (the app stopped or exited): unblock a wait too.
            stop.store(true, Ordering::Relaxed);
            let _ = tx.send(None);
        })
        .ok();
    rx
}

fn format_session_event(ev: SessionEvent) -> Value {
    match ev {
        SessionEvent::SessionCreated(c) => json!({
            "event": "session_created",
            "session": c.session,
            "brain": c.brain,
            "provider": c.provider,
            "decider": c.decider,
        }),
        SessionEvent::Label(l) => json!({
            "event": "label",
            "label": l.label,
            "detail": l.detail,
        }),
        SessionEvent::Say(text) => json!({
            "event": "say",
            "text": text,
        }),
        SessionEvent::TaskUpdated(t) => json!({
            "event": "task_updated",
            "task_id": t.task_id,
            "state": t.state,
            "title": t.title,
        }),
        SessionEvent::CommandResults(results) => json!({
            "event": "command_results",
            "results": results,
        }),
        SessionEvent::OverlayDraw(payload) => json!({
            "event": "overlay_draw",
            "draw": payload,
        }),
        SessionEvent::OverlayClear { by } => json!({
            "event": "overlay_clear",
            "by": by,
        }),
        SessionEvent::Error { code, message } => json!({
            "event": "error",
            "code": code,
            "message": message,
        }),
        SessionEvent::Stopped { reason } => json!({
            "event": "stopped",
            "reason": reason,
        }),
    }
}

/// Run interactive JSON-lines `--stdio` session loop for the desktop app.
pub fn run_stdio<F>(client_name: &str, disclosure_fn: fn(&Args) -> String, real_factory: F) -> i32
where
    F: Fn(Option<&str>) -> Result<(Backends, RunHooks), String>,
{
    let stop_signal = Arc::new(AtomicBool::new(false));
    let rx = spawn_stdin_reader(stop_signal.clone());
    emit_json(&json!({ "event": "ready" }));

    let (brain, mode_str, drive_consent, private, enable_draw, fake) = loop {
        match rx.recv() {
            Ok(Some(Ok(StdioCommand::Start {
                brain,
                mode,
                drive_consent,
                private,
                enable_draw,
                fake,
            }))) => break (brain, mode, drive_consent, private, enable_draw, fake),
            Ok(Some(Ok(StdioCommand::Stop))) | Ok(None) | Err(_) => {
                emit_json(&json!({ "event": "stopped", "reason": "stopped before start" }));
                return 0;
            }
            Ok(Some(Ok(_))) => {
                emit_json(&json!({ "event": "error", "message": "send start command first" }));
            }
            Ok(Some(Err(e))) => {
                emit_json(&json!({ "event": "error", "message": e }));
            }
        }
    };

    let Some(mode) = Mode::parse(&mode_str) else {
        emit_json(&json!({ "event": "error", "message": format!("invalid mode: {mode_str}") }));
        return 2;
    };
    if mode == Mode::Drive && !drive_consent {
        emit_json(&json!({ "event": "error", "message": "drive mode requires explicit drive_consent" }));
        return 2;
    }

    let (backends, hooks) = if fake {
        let target = private.as_ref().map(|_| FAKE_TARGET);
        (
            fakes::backends(target).0,
            RunHooks {
                target: target.unwrap_or(FAKE_TARGET),
                user_events: Box::new(Vec::new),
            },
        )
    } else {
        match real_factory(private.as_deref()) {
            Ok(res) => res,
            Err(e) => {
                emit_json(&json!({ "event": "error", "message": e }));
                return 1;
            }
        }
    };

    let args = Args {
        brain: brain.clone(),
        text: None,
        mode,
        private: private.clone(),
        fake,
        drive_consent,
        seconds: 0,
    };
    let disclosure = if fake {
        "Fake mode: nothing is captured or touched.".to_string()
    } else {
        disclosure_fn(&args)
    };

    let mut cfg = ClientConfig::new(client_name);
    cfg.mode = mode;
    cfg.drive_consent = drive_consent;
    cfg.enable_draw = enable_draw;
    if let Some(name) = &private {
        cfg.scope = CaptureScope::Private {
            display: 1,
            binding: if fake { FAKE_TARGET } else { hooks.target },
            name: name.clone(),
        };
    }

    let transport = match WsTransport::connect(&brain, Duration::from_secs(5)) {
        Ok(t) => t,
        Err(e) => {
            emit_json(&json!({ "event": "error", "message": e }));
            return 1;
        }
    };

    let rx = Rc::new(rx);
    let pending: Rc<RefCell<VecDeque<StdioCommand>>> = Rc::new(RefCell::new(VecDeque::new()));
    let stop_requested = Rc::new(RefCell::new(false));
    let mut client = Client::new(cfg, transport, backends);
    client.set_user_monitor(hooks.user_events);
    client.set_stop_flag(stop_signal);
    client.set_event_sink(Box::new(|ev| {
        emit_json(&format_session_event(ev));
    }));

    {
        let rx_c = rx.clone();
        let pending_c = pending.clone();
        let stop_c = stop_requested.clone();
        client.set_confirm_handler(Box::new(move |req: &ConfirmRequest| {
            emit_json(&json!({
                "event": "confirm_request",
                "confirm_id": req.confirm_id,
                "cmd_id": req.cmd_id,
                "summary": req.summary,
                "countdown_s": req.countdown_s,
            }));
            let timeout = Duration::from_secs_f64(req.countdown_s.clamp(1.0, 120.0));
            let deadline = Instant::now() + timeout;
            while Instant::now() < deadline {
                let wait = deadline
                    .saturating_duration_since(Instant::now())
                    .min(Duration::from_millis(50));
                match rx_c.recv_timeout(wait) {
                    Ok(Some(Ok(StdioCommand::ConfirmReply { confirm_id, approved })))
                        if confirm_id == req.confirm_id =>
                    {
                        return approved;
                    }
                    Ok(Some(Ok(StdioCommand::Stop))) | Ok(None) | Err(RecvTimeoutError::Disconnected) => {
                        *stop_c.borrow_mut() = true;
                        return false;
                    }
                    Ok(Some(Ok(other))) => {
                        pending_c.borrow_mut().push_back(other);
                    }
                    Ok(Some(Err(e))) => {
                        emit_json(&json!({ "event": "error", "message": e }));
                    }
                    Err(RecvTimeoutError::Timeout) => {}
                }
            }
            false
        }));
    }

    if let Err(e) = client.start(Duration::from_secs(5)) {
        emit_json(&json!({ "event": "error", "message": e }));
        return 1;
    }
    emit_json(&json!({
        "event": "disclosure",
        "text": disclosure,
    }));
    let _ = client.capture_once();

    let mut last_frame = Instant::now();
    let mut exit_reason = "stopped".to_string();

    loop {
        if *stop_requested.borrow() || client.stopped() {
            if client.stopped() {
                exit_reason = "Esc pressed twice".into();
            }
            break;
        }
        while let Ok(item) = rx.try_recv() {
            match item {
                Some(Ok(cmd)) => pending.borrow_mut().push_back(cmd),
                Some(Err(e)) => emit_json(&json!({ "event": "error", "message": e })),
                None => {
                    *stop_requested.borrow_mut() = true;
                    break;
                }
            }
        }
        while let Some(cmd) = pending.borrow_mut().pop_front() {
            match cmd {
                StdioCommand::SendText { text } => {
                    let _ = client.capture_once();
                    if let Err(e) = client.send_text(&text) {
                        emit_json(&json!({ "event": "error", "message": e }));
                    }
                }
                StdioCommand::SendAudio { pcm_b64 } => match decode_base64(&pcm_b64) {
                    Ok(pcm) => {
                        let _ = client.capture_once();
                        if let Err(e) = client.send_audio_pcm(&pcm) {
                            emit_json(&json!({ "event": "error", "message": e }));
                        }
                    }
                    Err(e) => emit_json(&json!({ "event": "error", "message": e })),
                },
                StdioCommand::ClearDrawings => {
                    let _ = client.send_draw_cleared();
                }
                StdioCommand::Stop => {
                    *stop_requested.borrow_mut() = true;
                    break;
                }
                StdioCommand::ConfirmReply { .. } | StdioCommand::Start { .. } => {}
            }
        }
        if *stop_requested.borrow() {
            break;
        }
        if let Err(e) = client.poll_user() {
            emit_json(&json!({ "event": "error", "message": e }));
            break;
        }
        if client.stopped() {
            exit_reason = "Esc pressed twice".into();
            break;
        }
        match client.pump(Duration::from_millis(50)) {
            Ok(_) => {}
            Err(e) => {
                emit_json(&json!({ "event": "error", "message": e }));
                exit_reason = "brain disconnected".into();
                break;
            }
        }
        if client.stopped() {
            exit_reason = "Esc pressed twice".into();
            break;
        }
        if last_frame.elapsed() >= Duration::from_millis(700) {
            let _ = client.capture_once();
            last_frame = Instant::now();
        }
    }

    let _ = client.release_input();
    emit_json(&json!({ "event": "stopped", "reason": exit_reason }));
    0
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decodes_base64_cleanly() {
        assert_eq!(decode_base64("").unwrap(), b"");
        assert_eq!(decode_base64("AQID").unwrap(), &[1, 2, 3]);
        assert_eq!(decode_base64("SGVsbG8=").unwrap(), b"Hello");
        assert_eq!(decode_base64("Zm8=\n").unwrap(), b"fo");
        assert!(decode_base64("abc").is_err());
        assert!(decode_base64("a=== ").is_err());
        let oversized = "A".repeat(MAX_AUDIO_B64_LEN + 4);
        assert!(decode_base64(&oversized).is_err());
    }

    #[test]
    fn parses_stdio_commands_and_formats_windows() {
        let start: StdioCommand = serde_json::from_str(r#"{"cmd":"start","mode":"guide"}"#).unwrap();
        assert_eq!(
            start,
            StdioCommand::Start {
                brain: DEFAULT_BRAIN_URL.into(),
                mode: "guide".into(),
                drive_consent: false,
                private: None,
                enable_draw: true,
                fake: false,
            }
        );
        let audio: StdioCommand = serde_json::from_str(r#"{"cmd":"send_audio","pcm_b64":"AAAA"}"#).unwrap();
        assert_eq!(audio, StdioCommand::SendAudio { pcm_b64: "AAAA".into() });
        let w = format_windows_json(&[WindowEntry {
            pid: 42,
            exe: "notepad.exe".into(),
            title: "Untitled - Notepad".into(),
            hwnd: 100,
            rect: [0, 0, 800, 600],
        }]);
        assert!(w.contains("notepad.exe") && w.contains("Untitled - Notepad"));
    }
}
