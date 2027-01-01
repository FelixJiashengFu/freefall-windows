//! One client session with the brain: send frames and element tables, run the
//! brain's commands through the mode gate, answer confirmations and queries.
//!
//! Defaults are the safe ones: dry-run mode (plan, post nothing), full-screen
//! capture unless the user picks Private mode, confirmations denied by a
//! client without UI, Esc twice stops everything.

use std::collections::VecDeque;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::{Value, json};

use crate::backend::{AxAction, Backends};
use crate::lines::{self, DrawCommand, Line};
use crate::media::{self, MediaKind};
use crate::plan::{self, Mapping};
use crate::privacy::{self, AxNode, CaptureScope, FrameGuard, TargetBinding};
use crate::protocol::*;
use crate::safety::{self, ConfirmPolicy, Decision, EVENT_TAG, InputArbiter, UserEvent, UserEventKind};
use crate::transport::{Incoming, Transport};

#[derive(Debug, Clone)]
pub struct ClientConfig {
    /// `client` in session.create, e.g. "freefall-windows/0.1".
    pub client_name: String,
    pub mode: Mode,
    pub scope: CaptureScope,
    pub drive_consent: bool,
    pub confirm: ConfirmPolicy,
    /// `platform` in session.create (macos, windows, linux): the brain plans
    /// ctrl shortcuts on Windows and Linux. From the client name by default.
    pub platform: Option<String>,
    /// Advertise `draw` capability in `session.create` (for GUI clients with overlay).
    pub enable_draw: bool,
}

impl ClientConfig {
    pub fn new(client_name: &str) -> Self {
        ClientConfig {
            client_name: client_name.to_string(),
            mode: Mode::DryRun,
            scope: CaptureScope::FullScreen { display: 1 },
            drive_consent: false,
            confirm: ConfirmPolicy::Deny,
            platform: platform_of(client_name).map(str::to_string),
            enable_draw: false,
        }
    }
}

/// Real-time events emitted to an embedded host (e.g. Windows `--stdio` bridge).
#[derive(Debug, Clone)]
pub enum SessionEvent {
    SessionCreated(SessionCreated),
    Label(LabelUpdated),
    Say(String),
    TaskUpdated(TaskUpdated),
    CommandResults(Vec<CommandResult>),
    OverlayDraw(Value),
    OverlayClear { by: String },
    Error { code: String, message: String },
    Stopped { reason: String },
}

/// Drains the user's input since the last call (the OS monitor).
pub type UserMonitor = Box<dyn FnMut() -> Vec<UserEvent>>;
/// Interactive confirmation prompt handler (`confirm.request` -> approved).
pub type ConfirmHandler = Box<dyn FnMut(&ConfirmRequest) -> bool>;
/// Real-time session event listener.
pub type EventSink = Box<dyn FnMut(SessionEvent)>;

const KEEP_FRAMES: usize = 16;
const KEEP_TABLES: usize = 8;
/// How long one `wait` slice sleeps before the user monitor is polled again.
const WAIT_SLICE: Duration = Duration::from_millis(20);

pub struct Client<T: Transport> {
    pub cfg: ClientConfig,
    t: T,
    b: Backends,
    started: Instant,
    ids: u64,
    pub session: Option<String>,
    seq: u32,
    frames: VecDeque<(u32, Mapping)>,
    guard: FrameGuard,
    tables: VecDeque<(String, Vec<AxElement>)>,
    last_table: Option<(Vec<AxElement>, [u32; 2])>,
    last_secure_rects: Vec<[i64; 4]>,
    table_serial: u32,
    audio_seq: u32,
    active_drawings: bool,
    arbiter: InputArbiter,
    in_flight: Vec<String>,
    stopped: bool,
    /// A wait was interrupted while it ran: the rest of this command batch
    /// must not run, and its results are NACKed like any other takeover.
    abort_batch: bool,
    /// Optional signal from an embedder (the `--stdio` bridge) that the run
    /// is being stopped. A wait checks it between slices.
    stop_flag: Option<Arc<AtomicBool>>,
    /// The OS user-input monitor (low-level hooks on Windows), polled between
    /// brain messages and before every command, so takeover and Esc twice
    /// fire while a batch runs.
    monitor: Option<UserMonitor>,
    confirm_handler: Option<ConfirmHandler>,
    event_sink: Option<EventSink>,
    /// Local-only notes (never sent to the brain or a model).
    pub log: Vec<String>,
    pub said: Vec<String>,
    pub labels: Vec<String>,
    pub results: Vec<CommandResult>,
}

impl<T: Transport> Client<T> {
    pub fn new(cfg: ClientConfig, t: T, b: Backends) -> Self {
        let guard = FrameGuard::new(&cfg.scope);
        Client {
            cfg,
            t,
            b,
            started: Instant::now(),
            ids: 0,
            session: None,
            seq: 0,
            frames: VecDeque::new(),
            guard,
            tables: VecDeque::new(),
            last_table: None,
            last_secure_rects: Vec::new(),
            table_serial: 0,
            audio_seq: 0,
            active_drawings: false,
            arbiter: InputArbiter::new(),
            in_flight: Vec::new(),
            stopped: false,
            abort_batch: false,
            stop_flag: None,
            monitor: None,
            confirm_handler: None,
            event_sink: None,
            log: Vec::new(),
            said: Vec::new(),
            labels: Vec::new(),
            results: Vec::new(),
        }
    }

    pub fn set_confirm_handler(&mut self, handler: ConfirmHandler) {
        self.confirm_handler = Some(handler);
    }

    pub fn set_event_sink(&mut self, sink: EventSink) {
        self.event_sink = Some(sink);
    }

    /// Let a wait notice that the consumer is stopping (the `--stdio` bridge
    /// sets this from its stdin Stop command). Without it, a wait would only
    /// end when its time is up or the user monitor interrupts it.
    pub fn set_stop_flag(&mut self, flag: Arc<AtomicBool>) {
        self.stop_flag = Some(flag);
    }

    fn emit(&mut self, ev: SessionEvent) {
        if let Some(sink) = self.event_sink.as_mut() {
            sink(ev);
        }
    }

    pub fn now(&self) -> f64 {
        self.started.elapsed().as_secs_f64()
    }

    pub fn stopped(&self) -> bool {
        self.stopped
    }

    fn send(&mut self, kind: &str, data: &impl Serialize) -> Result<(), String> {
        self.ids += 1;
        let text = encode(kind, self.session.as_deref(), self.now(), self.ids, data);
        self.t.send_text(text)
    }

    fn binding(&self) -> Option<TargetBinding> {
        self.cfg.scope.binding()
    }

    /// Send `session.create` and wait for `session.created`.
    pub fn start(&mut self, timeout: Duration) -> Result<SessionCreated, String> {
        let mut modes = vec![Mode::DryRun];
        if self.cfg.mode != Mode::DryRun {
            modes.push(self.cfg.mode);
        }
        let target_app = match &self.cfg.scope {
            CaptureScope::Private { name, .. } => Some(name.clone()),
            CaptureScope::FullScreen { .. } => None,
        };
        let mut capabilities = vec![CAPABILITIES[0].to_string()];
        if target_app.is_some() {
            capabilities.push(CAPABILITIES[1].to_string()); // element tables need a bound target
        }
        if self.cfg.enable_draw {
            capabilities.push(CAPABILITY_DRAW.to_string());
        }
        let create = SessionCreate {
            client: self.cfg.client_name.clone(),
            displays: self.b.capture.displays(),
            modes,
            mode: self.cfg.mode,
            input_backend: if self.cfg.mode.posts_nothing() {
                "dry-run".into()
            } else {
                self.b.input.name().into()
            },
            target_app,
            capabilities,
            drive_consent: (self.cfg.mode == Mode::Drive).then_some(self.cfg.drive_consent),
            platform: self.cfg.platform.clone(),
        };
        self.send(ev::SESSION_CREATE, &create)?;
        let deadline = Instant::now() + timeout;
        while Instant::now() < deadline {
            if let Some(BrainEvent::SessionCreated(c)) = self.pump(deadline - Instant::now())? {
                return Ok(c);
            }
        }
        Err("no session.created from the brain".into())
    }

    pub fn send_text(&mut self, text: &str) -> Result<(), String> {
        self.send(ev::INPUT_TEXT_APPEND, &json!({ "text": text }))
    }

    /// Stream 24 kHz mono little-endian PCM16 audio frames followed by `input.audio.end`.
    pub fn send_audio_pcm(&mut self, pcm_24k_mono: &[u8]) -> Result<(), String> {
        const CHUNK_BYTES: usize = 1920; // 40 ms at 24 kHz mono 16-bit
        if !pcm_24k_mono.is_empty() {
            for chunk in pcm_24k_mono.chunks(CHUNK_BYTES) {
                self.audio_seq += 1;
                let frame = media::encode(MediaKind::AudioIn, self.now(), self.audio_seq, chunk);
                self.t.send_binary(frame)?;
            }
        }
        self.send(ev::INPUT_AUDIO_END, &json!({}))
    }

    /// Clear overlay drawings locally and notify the brain when `draw` is enabled.
    pub fn send_draw_cleared(&mut self) -> Result<(), String> {
        self.active_drawings = false;
        self.emit(SessionEvent::OverlayClear { by: "user".into() });
        if self.cfg.enable_draw {
            self.send(
                ev::DRAW_EVENT,
                &DrawEvent {
                    kind: "cleared".into(),
                    ids: None,
                    by: Some("user".into()),
                },
            )?;
        }
        Ok(())
    }

    /// Capture and send one frame if the scope allows it, then the target's
    /// element table (Private mode). Returns whether a frame was sent.
    pub fn capture_once(&mut self) -> Result<bool, String> {
        if self.stopped || self.guard.tripped().is_some() {
            return Ok(false);
        }
        let display = self.cfg.scope.display();
        let bounds = self.b.capture.display_bounds(display).ok_or("unknown display")?;
        let windows = self.b.capture.windows();
        let plan = match privacy::plan_capture(&self.cfg.scope, bounds, &windows) {
            Ok(p) => p,
            Err(why) => {
                self.log.push(format!("no frame: {why:?}"));
                return Ok(false);
            }
        };
        let frame = self.b.capture.grab(display, &plan)?;
        if !self.guard.allow(frame.owner, self.b.probe.as_ref()) {
            self.log
                .push(format!("capture stopped: {}", self.guard.tripped().unwrap_or("guard")));
            return Ok(false);
        }
        self.seq += 1;
        let seq = self.seq;
        let size = [frame.width, frame.height];
        self.t
            .send_binary(media::encode(MediaKind::ScreenFrame, self.now(), seq, &frame.jpeg))?;
        let private = plan.keep.is_some();
        let meta = FrameMeta {
            seq,
            width: frame.width,
            height: frame.height,
            display,
            scale: frame.width as f64 / plan.region[2],
            changed_rect: None,
            region: private.then_some(plan.region),
            windows: plan.windows,
        };
        self.send(ev::FRAME_META, &meta)?;
        self.frames.push_back((
            seq,
            Mapping {
                region: plan.region,
                frame: size,
            },
        ));
        while self.frames.len() > KEEP_FRAMES {
            self.frames.pop_front();
        }
        if let Some(target) = self.binding() {
            self.send_table(target, seq, plan.region, size)?;
        }
        Ok(true)
    }

    fn send_table(&mut self, target: TargetBinding, seq: u32, region: [f64; 4], size: [u32; 2]) -> Result<(), String> {
        let tree = self.b.ax.tree(target, region, size)?;
        self.last_secure_rects.clear();
        collect_secure_rects(&tree, &mut self.last_secure_rects);
        let (elements, truncated) = privacy::element_table(&tree, target, size);
        if self.last_table.as_ref() == Some(&(elements.clone(), size))
            && let Some((table, _)) = self.tables.back()
        {
            let table = table.clone();
            return self.send(
                ev::AX_ELEMENTS,
                &AxElements {
                    table,
                    frame_seq: seq,
                    frame: size,
                    elements: None,
                    truncated: None,
                    unchanged: Some(true),
                },
            );
        }
        self.table_serial += 1;
        let table = format!("t{}", self.table_serial);
        self.tables.push_back((table.clone(), elements.clone()));
        while self.tables.len() > KEEP_TABLES {
            self.tables.pop_front();
        }
        self.last_table = Some((elements.clone(), size));
        self.send(
            ev::AX_ELEMENTS,
            &AxElements {
                table,
                frame_seq: seq,
                frame: size,
                elements: Some(elements),
                truncated: truncated.then_some(true),
                unchanged: None,
            },
        )
    }

    /// Receive and handle at most one message.
    pub fn pump(&mut self, timeout: Duration) -> Result<Option<BrainEvent>, String> {
        let text = match self.t.recv(timeout)? {
            None | Some(Incoming::Binary(_)) => return Ok(None), // agent voice: not in this skeleton
            Some(Incoming::Closed) => return Err("brain closed the session".into()),
            Some(Incoming::Text(t)) => t,
        };
        let event = BrainEvent::parse(&text)?;
        self.handle(&event)?;
        Ok(Some(event))
    }

    fn handle(&mut self, event: &BrainEvent) -> Result<(), String> {
        match event {
            BrainEvent::SessionCreated(c) => {
                self.session = Some(c.session.clone());
                self.emit(SessionEvent::SessionCreated(c.clone()));
            }
            BrainEvent::Label(l) => {
                self.labels.push(l.label.clone());
                self.emit(SessionEvent::Label(l.clone()));
            }
            BrainEvent::Say(s) => {
                self.said.push(s.text.clone());
                self.emit(SessionEvent::Say(s.text.clone()));
            }
            BrainEvent::Error(e) => {
                self.log.push(format!("brain error {}: {}", e.code, e.message));
                self.emit(SessionEvent::Error {
                    code: e.code.clone(),
                    message: e.message.clone(),
                });
            }
            BrainEvent::InkDraw(ink) => {
                if ink.shape == "clear" {
                    self.active_drawings = false;
                    self.emit(SessionEvent::OverlayClear { by: "brain".into() });
                } else {
                    match self.map_ink_draw(ink) {
                        Ok(Some(payload)) => {
                            self.active_drawings = true;
                            self.emit(SessionEvent::OverlayDraw(payload));
                        }
                        Ok(None) => {}
                        Err(e) => {
                            // ink.draw has no reply channel. Keep the password
                            // field untouched and surface the same refusal code
                            // the draw lines use.
                            self.log.push(format!("ink.draw refused: {e}"));
                            let code = if e.starts_with("draw_secure_field") {
                                "draw_secure_field"
                            } else {
                                "ink_draw"
                            };
                            self.emit(SessionEvent::Error {
                                code: code.into(),
                                message: e,
                            });
                        }
                    }
                }
            }
            BrainEvent::Commands(c) => {
                let mut results: Vec<CommandResult> = Vec::new();
                for (i, cmd) in c.cmds.iter().enumerate() {
                    // In flight: this command and the ones after it.
                    self.in_flight = c.cmds[i..].iter().map(|c| c.cmd_id.clone()).collect();
                    // The user moves first: a takeover or Esc twice since the
                    // last command NACKs the rest, which then never run.
                    if self.poll_user()? != Decision::Ignore {
                        let at = self.now();
                        results.extend(c.cmds[i..].iter().map(|c| CommandResult {
                            cmd_id: c.cmd_id.clone(),
                            ok: false,
                            at,
                            error: Some("bad_command: interrupted by the user".into()),
                            observed: None,
                        }));
                        break;
                    }
                    results.push(self.execute(cmd));
                    // A wait can be interrupted while it runs (Esc twice, a
                    // takeover, or the bridge stopping). Its NACK has gone
                    // out; this batch ends here, the rest never runs.
                    if self.abort_batch {
                        self.abort_batch = false;
                        let at = self.now();
                        results.extend(c.cmds[i + 1..].iter().map(|c| CommandResult {
                            cmd_id: c.cmd_id.clone(),
                            ok: false,
                            at,
                            error: Some("bad_command: interrupted by the user".into()),
                            observed: None,
                        }));
                        break;
                    }
                }
                self.in_flight.clear();
                self.results.extend(results.iter().cloned());
                self.emit(SessionEvent::CommandResults(results.clone()));
                self.send(ev::COMMAND_RESULTS, &CommandResults { results })?;
            }
            BrainEvent::ConfirmRequest(r) => {
                let approved = if self.stopped {
                    false
                } else if let Some(handler) = self.confirm_handler.as_mut() {
                    handler(r)
                } else {
                    self.cfg.confirm == ConfirmPolicy::Approve
                };
                self.log.push(format!("confirm {:?}: {}", approved, r.summary));
                self.send(
                    ev::CONFIRM_REPLY,
                    &ConfirmReply {
                        confirm_id: r.confirm_id.clone(),
                        approved,
                    },
                )?;
            }
            BrainEvent::AxQuery(q) => {
                // Only the bound target's elements; without one, nothing (no other app is read).
                let (elements, frame) = match (self.binding(), self.frames.back().map(|(_, m)| *m)) {
                    (Some(target), Some(m)) => {
                        let tree = self.b.ax.tree(target, m.region, m.frame)?;
                        (privacy::element_table(&tree, target, m.frame).0, Some(m.frame))
                    }
                    _ => (Vec::new(), None),
                };
                let app = match &self.cfg.scope {
                    CaptureScope::Private { name, .. } => Some(name.clone()),
                    CaptureScope::FullScreen { .. } => None,
                };
                self.send(
                    ev::AX_RESULT,
                    &AxResult {
                        query_id: q.query_id.clone(),
                        app,
                        elements,
                        frame,
                    },
                )?;
            }
            BrainEvent::TaskUpdated(t) => {
                self.emit(SessionEvent::TaskUpdated(t.clone()));
            }
            BrainEvent::Other(_) => {}
        }
        Ok(())
    }

    fn execute(&mut self, c: &WireCommand) -> CommandResult {
        let outcome = self.run(c);
        let at = self.now();
        match outcome {
            Ok(observed) => CommandResult {
                cmd_id: c.cmd_id.clone(),
                ok: true,
                at,
                error: None,
                observed: Some(observed),
            },
            Err(error) => CommandResult {
                cmd_id: c.cmd_id.clone(),
                ok: false,
                at,
                error: Some(error),
                observed: None,
            },
        }
    }

    fn run(&mut self, c: &WireCommand) -> Result<Value, String> {
        if self.stopped {
            return Err("bad_command: stopped by the user".into());
        }
        let line = lines::parse(&c.line).map_err(|e| format!("bad_command: {e}"))?;
        if let Line::Draw(draw) = &line {
            return self.run_draw(c, draw);
        }
        // `wait` posts nothing, but the brain expects the delay before it is
        // acknowledged. Handle it before the no-input shortcut.
        if let Line::Wait { ms } = &line {
            return self.wait_for(*ms);
        }
        if !line.posts_input() {
            return Ok(json!({ "via": "noop" }));
        }
        let target = self.binding();
        safety::check_mode(self.cfg.mode, c.mode, self.cfg.drive_consent, target.is_some())?;
        if line.is_element() {
            return self.run_element(c, &line);
        }
        if matches!(&line, Line::Release { key } if key == "all") {
            if self.cfg.mode == Mode::DryRun {
                return Ok(json!({ "via": "dry-run", "planned": ["release all"] }));
            }
            let released = self.release_input();
            return Ok(json!({ "via": "hid-events", "released": released }));
        }
        if let Line::Open { target } = &line {
            return self.open(target);
        }
        let seq = c.frame_seq.or(c.seq).ok_or("no_frame_mapping")?;
        let mapping = self
            .frames
            .iter()
            .find(|(s, _)| *s == seq)
            .map(|(_, m)| *m)
            .ok_or("no_frame_mapping")?;
        let events = plan::plan(&line, &mapping)?;
        if self.cfg.mode == Mode::DryRun {
            let planned: Vec<String> = events.iter().map(ToString::to_string).collect();
            return Ok(json!({ "via": "dry-run", "planned": planned }));
        }
        match self.b.input.post(&events, self.cfg.mode, target) {
            Ok(via) => Ok(json!({ "via": via })),
            Err(e) => {
                // Part of the events may have gone out: let go of anything
                // the agent still holds before reporting the failure.
                let released = self.release_input();
                if !released.is_empty() {
                    self.log.push(format!("released after a failed post: {released:?}"));
                }
                Err(e)
            }
        }
    }

    /// Let go of every key and button the agent holds (drive mode). Returns
    /// the names released; a failure is logged, never fatal.
    pub fn release_input(&mut self) -> Vec<String> {
        if self.cfg.mode.posts_nothing() {
            return Vec::new();
        }
        match self.b.input.release_all() {
            Ok(names) => names,
            Err(e) => {
                self.log.push(format!("release failed: {e}"));
                Vec::new()
            }
        }
    }

    /// Sleep for a `wait MS` line in short slices so takeover, Esc twice and
    /// an embedder's Stop interrupt it instead of sleeping the full time.
    fn wait_for(&mut self, ms: u64) -> Result<Value, String> {
        if ms == 0 {
            return Ok(json!({ "via": "noop" }));
        }
        let deadline = Instant::now() + Duration::from_millis(ms);
        loop {
            if self.stopped {
                self.abort_batch = true;
                return Err("bad_command: stopped by the user".into());
            }
            if self.stop_flag.as_ref().is_some_and(|flag| flag.load(Ordering::Relaxed)) {
                self.abort_batch = true;
                return Err("bad_command: stopped by the user".into());
            }
            if self.poll_user()? != Decision::Ignore {
                self.abort_batch = true;
                return Err("bad_command: interrupted by the user".into());
            }
            let now = Instant::now();
            if now >= deadline {
                return Ok(json!({ "via": "noop" }));
            }
            std::thread::sleep((deadline - now).min(WAIT_SLICE));
        }
    }

    /// The OS user-input monitor, polled between brain messages and before
    /// every command.
    pub fn set_user_monitor(&mut self, monitor: UserMonitor) {
        self.monitor = Some(monitor);
    }

    /// Feed everything the user did since the last poll to the session.
    /// Returns the strongest decision (KillAll over Interrupt over Ignore).
    pub fn poll_user(&mut self) -> Result<Decision, String> {
        let events = match self.monitor.as_mut() {
            Some(m) => m(),
            None => return Ok(Decision::Ignore),
        };
        let mut strongest = Decision::Ignore;
        for e in events {
            match self.on_user_event(e)? {
                Decision::KillAll => strongest = Decision::KillAll,
                Decision::Interrupt if strongest == Decision::Ignore => strongest = Decision::Interrupt,
                _ => {}
            }
        }
        Ok(strongest)
    }

    /// `open "name"`: no input events. A session with a target app opens only
    /// that app (`Notepad` is `notepad.exe`). Dry-run plans it; non-dry-run
    /// delegates to the client's input backend launcher.
    fn open(&mut self, name: &str) -> Result<Value, String> {
        let app = |s: &str| s.trim().to_lowercase().trim_end_matches(".exe").to_string();
        if let CaptureScope::Private { name: target, .. } = &self.cfg.scope
            && app(name) != app(target)
        {
            return Err("off_target_app".into());
        }
        if self.cfg.mode == Mode::DryRun {
            return Ok(json!({ "via": "dry-run", "planned": ["open"] }));
        }
        let via = self.b.input.open(name, self.cfg.mode == Mode::Drive)?;
        Ok(json!({ "via": via }))
    }

    fn mapping_for(&self, c: &WireCommand) -> Option<Mapping> {
        c.frame_seq
            .or(c.seq)
            .and_then(|seq| self.frames.iter().find(|(s, _)| *s == seq).map(|(_, m)| *m))
            .or_else(|| self.frames.back().map(|(_, m)| *m))
    }

    fn overlaps_secure(&self, rect: [i64; 4]) -> bool {
        if rect[2] <= 0 || rect[3] <= 0 {
            return false;
        }
        self.last_secure_rects.iter().any(|sr| {
            rect[0] < sr[0] + sr[2] && rect[0] + rect[2] > sr[0] && rect[1] < sr[1] + sr[3] && rect[1] + rect[3] > sr[1]
        })
    }

    fn point_in_secure(&self, x: i64, y: i64) -> bool {
        self.last_secure_rects
            .iter()
            .any(|sr| x >= sr[0] && x < sr[0] + sr[2] && y >= sr[1] && y < sr[1] + sr[3])
    }

    /// True when a frame-pixel segment intersects any secure rect. A line can
    /// cross a password field with both endpoints outside it; checking only
    /// the ends would draw over the field.
    fn segment_hits_secure(&self, x1: f64, y1: f64, x2: f64, y2: f64) -> bool {
        self.last_secure_rects
            .iter()
            .any(|rect| segment_hits_rect(x1, y1, x2, y2, *rect))
    }

    /// Would a legacy ink.draw (frame pixels) cover a password field? The
    /// same rule as the draw lines: a shape's frame box, or its points, must
    /// stay off every secure rect. Missing parameters leave it to the mapper
    /// to drop the line without drawing anything.
    fn ink_covers_secure(&self, ink: &InkDraw) -> bool {
        let p = &ink.params;
        let num = |key: &str| p.get(key).and_then(|v| v.as_f64());
        let box_hit = |x: f64, y: f64, w: f64, h: f64| {
            self.overlaps_secure([x.floor() as i64, y.floor() as i64, w.ceil() as i64, h.ceil() as i64])
        };
        let point_hit = |x: f64, y: f64| self.point_in_secure(x.floor() as i64, y.floor() as i64);
        match ink.shape.as_str() {
            "rect" => match (num("x"), num("y"), num("w"), num("h")) {
                (Some(x), Some(y), Some(w), Some(h)) => box_hit(x, y, w, h),
                _ => false,
            },
            "circle" => match (num("x"), num("y")) {
                (Some(x), Some(y)) => {
                    let r = num("r").unwrap_or(20.0).max(0.0);
                    box_hit(x - r, y - r, 2.0 * r, 2.0 * r)
                }
                _ => false,
            },
            "arrow" | "line" => match (num("x1"), num("y1"), num("x2"), num("y2")) {
                (Some(x1), Some(y1), Some(x2), Some(y2)) => self.segment_hits_secure(x1, y1, x2, y2),
                _ => false,
            },
            "text" => match (num("x"), num("y")) {
                (Some(x), Some(y)) => point_hit(x, y),
                _ => false,
            },
            _ => false,
        }
    }

    fn map_ink_draw(&self, ink: &InkDraw) -> Result<Option<Value>, String> {
        let Some(map) = self.frames.back().map(|(_, m)| *m) else {
            return Ok(None);
        };
        if self.ink_covers_secure(ink) {
            return Err("draw_secure_field: never drawn over a password field".into());
        }
        let build = || -> Option<Value> {
            let sx = map.region[2] / map.frame[0].max(1) as f64;
            let sy = map.region[3] / map.frame[1].max(1) as f64;
            let p = &ink.params;
            let mx = |v: f64| map.region[0] + v * sx;
            let my = |v: f64| map.region[1] + v * sy;
            let mut obj = serde_json::Map::new();
            let verb = if ink.shape == "rect" { "box" } else { ink.shape.as_str() };
            obj.insert("verb".into(), json!(verb));
            if let Some(c) = &ink.color {
                obj.insert("color".into(), json!(c));
            }
            if let Some(ttl) = ink.ttl_ms {
                obj.insert("ttl_ms".into(), json!(ttl));
            }
            match ink.shape.as_str() {
                "circle" => {
                    let x = p.get("x").and_then(|v| v.as_f64())?;
                    let y = p.get("y").and_then(|v| v.as_f64())?;
                    let r = p.get("r").and_then(|v| v.as_f64()).unwrap_or(20.0);
                    obj.insert("x".into(), json!(mx(x)));
                    obj.insert("y".into(), json!(my(y)));
                    obj.insert("r".into(), json!(r * (sx + sy) * 0.5));
                }
                "rect" => {
                    let x = p.get("x").and_then(|v| v.as_f64())?;
                    let y = p.get("y").and_then(|v| v.as_f64())?;
                    let w = p.get("w").and_then(|v| v.as_f64())?;
                    let h = p.get("h").and_then(|v| v.as_f64())?;
                    obj.insert("x".into(), json!(mx(x)));
                    obj.insert("y".into(), json!(my(y)));
                    obj.insert("w".into(), json!(w * sx));
                    obj.insert("h".into(), json!(h * sy));
                }
                "arrow" | "line" => {
                    let x1 = p.get("x1").and_then(|v| v.as_f64())?;
                    let y1 = p.get("y1").and_then(|v| v.as_f64())?;
                    let x2 = p.get("x2").and_then(|v| v.as_f64())?;
                    let y2 = p.get("y2").and_then(|v| v.as_f64())?;
                    obj.insert("x1".into(), json!(mx(x1)));
                    obj.insert("y1".into(), json!(my(y1)));
                    obj.insert("x2".into(), json!(mx(x2)));
                    obj.insert("y2".into(), json!(my(y2)));
                }
                "text" => {
                    let x = p.get("x").and_then(|v| v.as_f64())?;
                    let y = p.get("y").and_then(|v| v.as_f64())?;
                    let text = p.get("text").and_then(|v| v.as_str())?;
                    obj.insert("x".into(), json!(mx(x)));
                    obj.insert("y".into(), json!(my(y)));
                    obj.insert("text".into(), json!(text));
                }
                _ => return None,
            }
            Some(Value::Object(obj))
        };
        Ok(build())
    }

    fn run_draw(&mut self, c: &WireCommand, d: &DrawCommand) -> Result<Value, String> {
        if d.verb == "clear" {
            self.active_drawings = false;
            self.emit(SessionEvent::OverlayClear { by: "brain".into() });
            return Ok(json!({ "via": "overlay" }));
        }
        if d.verb == "erase" && d.id.is_some() && d.nums.is_empty() {
            self.emit(SessionEvent::OverlayDraw(json!({
                "verb": "erase",
                "id": d.id,
            })));
            return Ok(json!({ "via": "overlay" }));
        }
        let mut out = serde_json::Map::new();
        out.insert("verb".into(), json!(d.verb));
        if let Some(id) = &d.id {
            out.insert("id".into(), json!(id));
        }
        if let Some(color) = &d.color {
            out.insert("color".into(), json!(color));
        }
        if let Some(width) = d.width {
            out.insert("width".into(), json!(width));
        }
        if let Some(text) = &d.text {
            out.insert("text".into(), json!(text));
        }
        if let Some(k) = d.step_n {
            out.insert("step".into(), json!(k));
        }
        if d.keep {
            out.insert("keep".into(), json!(true));
        }
        if d.straight {
            out.insert("straight".into(), json!(true));
        }

        let map = self.mapping_for(c);
        if let Some(n) = d.element_n {
            let table_name = c.element.as_ref().map(|r| r.table.as_str());
            let table = match table_name {
                Some(t) => self.tables.iter().find(|(name, _)| name == t).map(|(_, els)| els),
                None => self.tables.back().map(|(_, els)| els),
            }
            .ok_or("stale_target")?;
            let el = table.iter().find(|e| e.n == Some(n)).ok_or("stale_target")?;
            if self.overlaps_secure([el.x, el.y, el.w, el.h]) {
                return Err("draw_secure_field: never drawn over a password field".into());
            }
            let m = map.ok_or("no_frame_mapping")?;
            let sx = m.region[2] / m.frame[0].max(1) as f64;
            let sy = m.region[3] / m.frame[1].max(1) as f64;
            let gx = m.region[0] + el.x as f64 * sx;
            let gy = m.region[1] + el.y as f64 * sy;
            let gw = el.w as f64 * sx;
            let gh = el.h as f64 * sy;
            if d.verb == "circle" {
                out.insert("x".into(), json!(gx + gw * 0.5));
                out.insert("y".into(), json!(gy + gh * 0.5));
                out.insert("r".into(), json!((gw.max(gh) * 0.5).max(14.0)));
            } else if d.verb == "arrow" {
                // The stem starts up-left of the element and ends at its
                // centre. Check the whole segment in frame pixels, not only
                // the element's box: it can cross another password field.
                let start = (
                    (el.x as f64 - 48.0 / sx).max(12.0 / sx),
                    (el.y as f64 - 36.0 / sy).max(12.0 / sy),
                );
                let end = (el.x as f64 + el.w as f64 * 0.5, el.y as f64 + el.h as f64 * 0.5);
                if self.segment_hits_secure(start.0, start.1, end.0, end.1) {
                    return Err("draw_secure_field: never drawn over a password field".into());
                }
                out.insert("x1".into(), json!((gx - 48.0).max(m.region[0] + 12.0)));
                out.insert("y1".into(), json!((gy - 36.0).max(m.region[1] + 12.0)));
                out.insert("x2".into(), json!(gx + gw * 0.5));
                out.insert("y2".into(), json!(gy + gh * 0.5));
            } else {
                out.insert("x".into(), json!(gx));
                out.insert("y".into(), json!(gy));
                out.insert("w".into(), json!(gw));
                out.insert("h".into(), json!(gh));
            }
        } else if !d.nums.is_empty() {
            let m = map.ok_or("no_frame_mapping")?;
            let sx = m.region[2] / m.frame[0].max(1) as f64;
            let sy = m.region[3] / m.frame[1].max(1) as f64;
            let mx = |px: i64| m.region[0] + px as f64 * sx;
            let my = |py: i64| m.region[1] + py as f64 * sy;
            match d.verb.as_str() {
                "box" | "highlight" | "ellipse" | "erase" if d.nums.len() >= 4 => {
                    let [x, y, w, h] = [d.nums[0], d.nums[1], d.nums[2], d.nums[3]];
                    if d.verb != "erase" && self.overlaps_secure([x, y, w, h]) {
                        return Err("draw_secure_field: never drawn over a password field".into());
                    }
                    out.insert("x".into(), json!(mx(x)));
                    out.insert("y".into(), json!(my(y)));
                    out.insert("w".into(), json!(w as f64 * sx));
                    out.insert("h".into(), json!(h as f64 * sy));
                }
                "circle" if d.nums.len() >= 3 => {
                    let [x, y, r] = [d.nums[0], d.nums[1], d.nums[2]];
                    if self.overlaps_secure([x - r, y - r, r * 2, r * 2]) {
                        return Err("draw_secure_field: never drawn over a password field".into());
                    }
                    out.insert("x".into(), json!(mx(x)));
                    out.insert("y".into(), json!(my(y)));
                    out.insert("r".into(), json!(r as f64 * (sx + sy) * 0.5));
                }
                "line" | "arrow" if d.nums.len() >= 4 => {
                    let [x1, y1, x2, y2] = [d.nums[0], d.nums[1], d.nums[2], d.nums[3]];
                    if self.segment_hits_secure(x1 as f64, y1 as f64, x2 as f64, y2 as f64) {
                        return Err("draw_secure_field: never drawn over a password field".into());
                    }
                    out.insert("x1".into(), json!(mx(x1)));
                    out.insert("y1".into(), json!(my(y1)));
                    out.insert("x2".into(), json!(mx(x2)));
                    out.insert("y2".into(), json!(my(y2)));
                }
                "stroke" if d.nums.len() >= 4 => {
                    let pts: Vec<[f64; 2]> = d.nums.chunks_exact(2).map(|p| [mx(p[0]), my(p[1])]).collect();
                    let points: Vec<(i64, i64)> = d.nums.chunks_exact(2).map(|p| (p[0], p[1])).collect();
                    if points.iter().any(|(x, y)| self.point_in_secure(*x, *y))
                        || points.windows(2).any(|w| {
                            self.segment_hits_secure(w[0].0 as f64, w[0].1 as f64, w[1].0 as f64, w[1].1 as f64)
                        })
                    {
                        return Err("draw_secure_field: never drawn over a password field".into());
                    }
                    out.insert("points".into(), json!(pts));
                }
                "pen" | "marker" if d.nums.len() >= 4 => {
                    let mut cx = d.nums[0];
                    let mut cy = d.nums[1];
                    if self.point_in_secure(cx, cy) {
                        return Err("draw_secure_field: never drawn over a password field".into());
                    }
                    let mut pts = vec![[mx(cx), my(cy)]];
                    for mv in d.nums[2..].chunks_exact(2) {
                        let (nx, ny) = (cx + mv[0], cy + mv[1]);
                        if self.point_in_secure(nx, ny)
                            || self.segment_hits_secure(cx as f64, cy as f64, nx as f64, ny as f64)
                        {
                            return Err("draw_secure_field: never drawn over a password field".into());
                        }
                        cx = nx;
                        cy = ny;
                        pts.push([mx(cx), my(cy)]);
                    }
                    out.insert("points".into(), json!(pts));
                }
                _ if d.nums.len() >= 2 => {
                    let [x, y] = [d.nums[0], d.nums[1]];
                    if self.point_in_secure(x, y) {
                        return Err("draw_secure_field: never drawn over a password field".into());
                    }
                    out.insert("x".into(), json!(mx(x)));
                    out.insert("y".into(), json!(my(y)));
                }
                _ => return Err("bad_command: missing draw coordinates".into()),
            }
        } else if d.verb != "answer" {
            return Err("bad_command: missing draw coordinates or element".into());
        }

        self.active_drawings = true;
        self.emit(SessionEvent::OverlayDraw(Value::Object(out)));
        Ok(json!({ "via": "overlay" }))
    }

    fn run_element(&mut self, c: &WireCommand, line: &Line) -> Result<Value, String> {
        let target = self.binding().ok_or("no_target_app")?;
        let r = c.element.as_ref().ok_or("bad_command: element line without a table")?;
        let n = match line {
            Line::PressElement { n } | Line::TypeElement { n, .. } | Line::FocusElement { n } => *n,
            _ => unreachable!(),
        };
        if n != r.n {
            return Err("bad_command: element id differs from the table reference".into());
        }
        let (_, table) = self.tables.iter().find(|(t, _)| *t == r.table).ok_or("stale_target")?;
        let el = table.iter().find(|e| e.n == Some(n)).cloned().ok_or("stale_target")?;
        // Re-read: the element must still be there with the same role, name and frame.
        let m = self.frames.back().map(|(_, m)| *m).ok_or("no_frame_mapping")?;
        let tree = self.b.ax.tree(target, m.region, m.frame)?;
        let (now, _) = privacy::element_table(&tree, target, m.frame);
        let same = |e: &AxElement| {
            e.role == el.role
                && (
                    e.title.as_ref(),
                    e.label.as_ref(),
                    e.placeholder.as_ref(),
                    e.id.as_ref(),
                ) == (
                    el.title.as_ref(),
                    el.label.as_ref(),
                    el.placeholder.as_ref(),
                    el.id.as_ref(),
                )
                && (e.x - el.x).abs() <= 1
                && (e.y - el.y).abs() <= 1
                && (e.w - el.w).abs() <= 1
                && (e.h - el.h).abs() <= 1
        };
        let current = now.into_iter().find(same).ok_or("stale_target")?;
        let action = match line {
            Line::PressElement { .. } => AxAction::Press,
            Line::FocusElement { .. } => AxAction::Focus,
            Line::TypeElement { text, .. } => AxAction::Insert(text.clone()),
            _ => unreachable!(),
        };
        if current.enabled == Some(false) && action != AxAction::Focus {
            return Err("element_disabled".into());
        }
        let read_back = json!({ "role": current.role, "title": current.title, "label": current.label });
        if self.cfg.mode == Mode::DryRun {
            let verb = match action {
                AxAction::Press => "press",
                AxAction::Focus => "focus",
                AxAction::Insert(_) => "insert",
            };
            return Ok(json!({ "via": "dry-run", "planned": [format!("ax {verb} #{n}")], "element": read_back }));
        }
        let via = self.b.ax.act(target, &current, &action)?;
        Ok(json!({ "via": via, "element": read_back }))
    }

    /// Feed one user input event from the OS monitor. Esc twice stops the
    /// session for good; other user input NACKs what is in flight.
    ///
    /// Takeover follows the macOS client: it applies while commands are in
    /// flight or the agent holds a key or button, and not in background or
    /// guide mode (the user keeps working elsewhere there). Esc twice applies
    /// in every mode. Both let go of whatever the agent holds.
    pub fn on_user_event(&mut self, e: UserEvent) -> Result<Decision, String> {
        if matches!(e.kind, UserEventKind::KeyDown { escape: true }) && e.tag != EVENT_TAG && self.active_drawings {
            let _ = self.send_draw_cleared();
        }
        let interrupts = !matches!(self.cfg.mode, Mode::Background | Mode::Guide);
        let busy = interrupts && (!self.in_flight.is_empty() || !self.b.input.held().is_empty());
        let d = self.arbiter.observe(e, busy);
        let scope = match d {
            Decision::Ignore => return Ok(d),
            Decision::Interrupt => NackScope::UserInput,
            Decision::KillAll => {
                self.stopped = true;
                self.emit(SessionEvent::Stopped {
                    reason: "Esc pressed twice".into(),
                });
                NackScope::Escape
            }
        };
        let released = self.release_input();
        let nack = InputNack {
            scope,
            cmd_ids: self.in_flight.clone(),
            released,
        };
        self.send(ev::INPUT_NACK, &nack)?;
        Ok(d)
    }

    /// `client.state` with the pointer and held keys. `frontmost` is the
    /// frontmost app instance; only the target's name is ever sent.
    pub fn send_state(
        &mut self,
        held: Vec<String>,
        pointer: Point,
        frontmost: Option<TargetBinding>,
    ) -> Result<(), String> {
        let state = ClientState {
            held,
            frontmost_app: privacy::frontmost_for_wire(frontmost, &self.cfg.scope),
            pointer,
            drive_consent: (self.cfg.mode == Mode::Drive).then_some(self.cfg.drive_consent),
        };
        self.send(ev::CLIENT_STATE, &state)
    }
}

/// Exit, an error or a panic: never leave a key or button down.
impl<T: Transport> Drop for Client<T> {
    fn drop(&mut self) {
        let _ = self.release_input();
    }
}

fn collect_secure_rects(nodes: &[AxNode], out: &mut Vec<[i64; 4]>) {
    for n in nodes {
        if n.secure {
            if n.rect[2] > 0 && n.rect[3] > 0 {
                out.push(n.rect);
            }
            continue;
        }
        collect_secure_rects(&n.children, out);
    }
}

/// Liang–Barsky: does the segment (x1, y1)-(x2, y2) in frame pixels intersect
/// the rectangle `[x, y, w, h]`? Endpoints inside count; so does a line that
/// only crosses the rectangle between its endpoints.
fn segment_hits_rect(x1: f64, y1: f64, x2: f64, y2: f64, rect: [i64; 4]) -> bool {
    let [rx, ry, rw, rh] = rect;
    if rw <= 0 || rh <= 0 {
        return false;
    }
    let (xmin, ymin) = (rx as f64, ry as f64);
    let (xmax, ymax) = ((rx + rw) as f64, (ry + rh) as f64);
    let (dx, dy) = (x2 - x1, y2 - y1);
    let mut t0 = 0.0_f64;
    let mut t1 = 1.0_f64;
    for (p, q) in [(-dx, x1 - xmin), (dx, xmax - x1), (-dy, y1 - ymin), (dy, ymax - y1)] {
        if p == 0.0 {
            if q < 0.0 {
                return false; // parallel to this edge and outside it
            }
            continue;
        }
        let r = q / p;
        if p < 0.0 {
            if r > t1 {
                return false;
            }
            t0 = t0.max(r);
        } else {
            if r < t0 {
                return false;
            }
            t1 = t1.min(r);
        }
    }
    t0 <= t1
}
