//! A whole client session against a scripted brain in memory, with the fake
//! OS backends. Nothing on this machine is captured or touched.

use std::time::{Duration, Instant};

use freefall_client_core::fakes::{self, FakeHandles};
use freefall_client_core::media;
use freefall_client_core::privacy::{AxNode, CaptureScope, TargetBinding};
use freefall_client_core::protocol::*;
use freefall_client_core::safety::{ConfirmPolicy, Decision, UserEvent, UserEventKind};
use freefall_client_core::transport::{Incoming, MemTransport, Transport, mem_pair};
use freefall_client_core::{Client, ClientConfig};
use serde_json::{Value, json};

const APP: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};
const T: Duration = Duration::from_millis(200);

struct Brain(MemTransport);

impl Brain {
    fn say(&mut self, kind: &str, data: Value) {
        let env = json!({"type": kind, "id": "evt_b", "session": "s_1", "ts": 1.0, "data": data});
        self.0.send_text(env.to_string()).unwrap();
    }
    /// The next text event from the client (binary frames are returned as `media`).
    fn next(&mut self) -> (String, Value) {
        match self.0.recv(T).unwrap().expect("client sent nothing") {
            Incoming::Text(t) => {
                let v: Value = serde_json::from_str(&t).unwrap();
                (v["type"].as_str().unwrap().to_string(), v["data"].clone())
            }
            Incoming::Binary(b) => {
                let (kind, _, seq, _) = media::decode(&b).unwrap();
                ("media".into(), json!({"kind": kind as u8, "seq": seq}))
            }
            Incoming::Closed => panic!("closed"),
        }
    }
    fn expect(&mut self, kind: &str) -> Value {
        let (k, d) = self.next();
        assert_eq!(k, kind, "{d}");
        d
    }
    fn idle(&mut self) -> bool {
        self.0.recv(Duration::from_millis(20)).unwrap().is_none()
    }
}

fn session(mode: Mode, private: bool) -> (Client<MemTransport>, Brain, FakeHandles) {
    let (client_end, brain_end) = mem_pair();
    let (backends, handles) = fakes::backends(private.then_some(APP));
    let mut cfg = ClientConfig::new("freefall-test/0.1");
    cfg.mode = mode;
    if private {
        cfg.scope = CaptureScope::Private {
            display: 1,
            binding: APP,
            name: "FixtureApp".into(),
        };
    }
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    let create = brain.expect("session.create");
    assert_eq!(create["mode"], json!(mode.as_str()));
    (c, brain, handles)
}

fn command(brain: &mut Brain, c: &mut Client<MemTransport>, cmds: Value) -> Vec<Value> {
    brain.say("computer.commands", json!({ "cmds": cmds }));
    c.pump(T).unwrap();
    brain.expect("computer.command.results")["results"]
        .as_array()
        .unwrap()
        .clone()
}

fn button(title: &str, rect: [i64; 4], enabled: bool) -> AxNode {
    AxNode {
        role: "button".into(),
        title: Some(title.into()),
        enabled,
        owner: Some(APP),
        rect,
        ..Default::default()
    }
}

#[test]
fn full_screen_dry_run_plans_and_posts_nothing() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    assert!(c.capture_once().unwrap());
    assert_eq!(brain.expect("media")["seq"], json!(1));
    let meta = brain.expect("media.frame.meta");
    assert_eq!((meta["width"].clone(), meta.get("region")), (json!(1280), None));
    assert!(brain.idle(), "no element table without a bound target");
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "click 640 360", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c2", "line": "type \"hello\"", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c3", "line": "say \"hi\"", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c4", "line": "click 640 360", "frame_seq": 99, "mode": "dry-run"},
            {"cmd_id": "c5", "line": "click 640 360", "frame_seq": 1, "mode": "drive"},
            {"cmd_id": "c6", "line": "press #1", "frame_seq": 1, "mode": "dry-run", "element": {"table": "t1", "n": 1}},
        ]),
    );
    assert_eq!(r[0]["observed"]["via"], json!("dry-run"));
    assert_eq!(
        r[0]["observed"]["planned"],
        json!(["mouse_move 640.5 360.5", "mouse_down left", "mouse_up left"])
    );
    assert_eq!(r[1]["observed"]["planned"], json!(["unicode 5 chars"]));
    assert_eq!(r[2]["observed"]["via"], json!("noop"));
    assert_eq!(r[3]["error"], json!("no_frame_mapping"));
    assert!(r[4]["error"].as_str().unwrap().starts_with("bad_command: mode drive"));
    assert_eq!(r[5]["error"], json!("no_target_app"));
    assert!(h.posted.borrow().is_empty(), "dry-run never posts");
    assert!(h.ax_reads.borrow().is_empty(), "no app is read without a target");
}

#[test]
fn confirmations_are_denied_and_queries_never_read_other_apps() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    assert_eq!(c.cfg.confirm, ConfirmPolicy::Deny);
    brain.say(
        "confirm.request",
        json!({"confirm_id": "k1", "cmd_id": "c1", "summary": "press return (send)", "countdown_s": 60}),
    );
    c.pump(T).unwrap();
    assert_eq!(
        brain.expect("confirm.reply"),
        json!({"confirm_id": "k1", "approved": false})
    );
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    assert_eq!(
        brain.expect("ax.result"),
        json!({"query_id": "q1", "app": null, "elements": []})
    );
    assert!(h.ax_reads.borrow().is_empty());
}

#[test]
fn private_background_session_acts_on_the_target_without_the_pointer() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    h.tree.borrow_mut().extend([
        button("Search", [600, 300, 80, 30], true),
        button("Later", [100, 100, 80, 30], false),
    ]);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    let meta = brain.expect("media.frame.meta");
    assert_eq!(meta["region"], json!([92.0, 92.0, 816.0, 516.0]));
    assert_eq!(meta["windows"], json!(1));
    let table = brain.expect("ax.elements");
    assert_eq!(table["table"], json!("t1"));
    assert_eq!(table["elements"][0]["title"], json!("Search"));
    assert_eq!(table["elements"][1]["enabled"], json!(false));
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    assert_eq!(brain.expect("ax.elements")["unchanged"], json!(true));

    let el = |n| json!({"table": "t1", "n": n});
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "press #1", "frame_seq": 2, "mode": "background", "element": el(1)},
            {"cmd_id": "c2", "line": "type #1 \"Jev\"", "frame_seq": 2, "mode": "background", "element": el(1)},
            {"cmd_id": "c3", "line": "press #2", "frame_seq": 2, "mode": "background", "element": el(2)},
            {"cmd_id": "c4", "line": "press #1", "frame_seq": 2, "mode": "background", "element": {"table": "t9", "n": 1}},
            {"cmd_id": "c5", "line": "click 10 10", "frame_seq": 2, "mode": "background"},
        ]),
    );
    assert_eq!(r[0]["observed"]["via"], json!("ax-press"));
    assert_eq!(r[1]["observed"]["via"], json!("ax-insert"));
    assert_eq!(r[2]["error"], json!("element_disabled"));
    assert_eq!(r[3]["error"], json!("stale_target"));
    assert_eq!(r[4]["observed"]["via"], json!("pid-events"));
    assert_eq!(h.acted.borrow().len(), 2);
    assert!(h.posted.borrow().iter().all(|(m, _)| *m == Mode::Background));

    // The element moved: the old table no longer holds.
    h.tree.borrow_mut()[0].rect = [10, 10, 80, 30];
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c6", "line": "press #1", "frame_seq": 2, "mode": "background", "element": el(1)}]),
    );
    assert_eq!(r[0]["error"], json!("stale_target"));
    // Queries answer with the target's elements only.
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    let res = brain.expect("ax.result");
    assert_eq!(res["app"], json!("FixtureApp"));
    assert_eq!(res["elements"].as_array().unwrap().len(), 2);
    assert!(h.ax_reads.borrow().iter().all(|b| *b == APP));
}

#[test]
fn private_capture_stops_for_good_when_the_pid_is_reused() {
    let (mut c, mut brain, h) = session(Mode::DryRun, true);
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    h.alive.borrow_mut().insert(APP.pid, 999); // same pid, another process
    assert!(!c.capture_once().unwrap());
    h.alive.borrow_mut().insert(APP.pid, APP.start_time);
    assert!(!c.capture_once().unwrap(), "latched");
    assert!(brain.idle(), "nothing sent after the guard tripped");
    assert_eq!(*h.grabs.borrow(), 2);
    assert!(c.log.iter().any(|l| l.contains("pid was reused")));
}

#[test]
fn escape_twice_nacks_and_stops_every_later_command() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    c.capture_once().unwrap();
    while !brain.idle() {}
    let esc = |t| UserEvent {
        kind: UserEventKind::KeyDown { escape: true },
        tag: 0,
        t,
    };
    assert_eq!(c.on_user_event(esc(1.0)).unwrap(), Decision::Ignore);
    assert_eq!(c.on_user_event(esc(1.4)).unwrap(), Decision::KillAll);
    assert_eq!(
        brain.expect("computer.input.nack"),
        json!({"scope": "escape", "cmd_ids": [], "released": []})
    );
    assert!(c.stopped());
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "click 10 10", "frame_seq": 1, "mode": "background"}]),
    );
    assert_eq!(r[0]["ok"], json!(false));
    assert!(h.posted.borrow().is_empty());
    assert!(!c.capture_once().unwrap());
}

#[test]
fn guide_mode_refuses_every_acting_command_and_posts_nothing() {
    let (mut c, mut brain, h) = session(Mode::Guide, true);
    h.tree.borrow_mut().push(button("Search", [600, 300, 80, 30], true));
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    let el = json!({"table": "t1", "n": 1});
    // A brain (buggy or compromised) sending acting lines in guide: every one refused here.
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "click 10 10", "frame_seq": 1, "mode": "guide"},
            {"cmd_id": "c2", "line": "press return", "frame_seq": 1},
            {"cmd_id": "c3", "line": "type \"hi\"", "frame_seq": 1, "mode": "guide"},
            {"cmd_id": "c4", "line": "press #1", "frame_seq": 1, "mode": "guide", "element": el},
            {"cmd_id": "c5", "line": "focus #1", "frame_seq": 1, "mode": "guide", "element": el},
            {"cmd_id": "c6", "line": "scroll 10 10 0 3", "frame_seq": 1, "mode": "guide"},
            {"cmd_id": "c7", "line": "say \"It is the blue button\"", "frame_seq": 1, "mode": "guide"},
        ]),
    );
    for res in &r[..6] {
        assert_eq!(res["ok"], json!(false), "{res}");
        assert_eq!(res["error"], json!("bad_command: guide mode never acts"), "{res}");
    }
    assert_eq!(r[6]["observed"]["via"], json!("noop"), "say is not input");
    assert!(h.posted.borrow().is_empty(), "nothing posted in guide");
    assert!(h.acted.borrow().is_empty(), "no accessibility action in guide");
}

#[test]
fn session_create_carries_the_platform() {
    let (client_end, brain_end) = mem_pair();
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
    let mut c = Client::new(
        ClientConfig::new("freefall-windows/0.1"),
        client_end,
        fakes::backends(None).0,
    );
    c.start(Duration::from_secs(1)).unwrap();
    assert_eq!(brain.expect("session.create")["platform"], json!("windows"));
    let (_, mut brain2) = {
        let (client_end, brain_end) = mem_pair();
        let mut b = Brain(brain_end);
        b.say("session.created", json!({"session": "s_2", "brain": "freefall/0.2"}));
        let mut c = Client::new(
            ClientConfig::new("freefall-test/0.1"),
            client_end,
            fakes::backends(None).0,
        );
        c.start(Duration::from_secs(1)).unwrap();
        (c, b)
    };
    assert_eq!(
        brain2.expect("session.create").get("platform"),
        None,
        "absent means macos"
    );
}

fn drive_session() -> (Client<MemTransport>, Brain, FakeHandles) {
    let (client_end, brain_end) = mem_pair();
    let (backends, handles) = fakes::backends(None);
    let mut cfg = ClientConfig::new("freefall-test/0.1");
    cfg.mode = Mode::Drive;
    cfg.drive_consent = true;
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    brain.expect("session.create");
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    (c, brain, handles)
}

fn cmd(id: &str, line: &str) -> Value {
    json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": "drive"})
}

/// A monitor that hands out one batch of user events per poll, in order.
fn monitor(polls: Vec<Vec<UserEvent>>) -> Box<dyn FnMut() -> Vec<UserEvent>> {
    let mut polls = polls.into_iter();
    Box::new(move || polls.next().unwrap_or_default())
}

const CLICK: UserEvent = UserEvent {
    kind: UserEventKind::MouseDown,
    tag: 0,
    t: 1.0,
};

fn esc(t: f64) -> UserEvent {
    UserEvent {
        kind: UserEventKind::KeyDown { escape: true },
        tag: 0,
        t,
    }
}

#[test]
fn escape_twice_releases_what_the_agent_holds() {
    let (mut c, mut brain, h) = drive_session();
    let r = command(
        &mut brain,
        &mut c,
        json!([cmd("c1", "hold control"), cmd("c2", "hold mouse")]),
    );
    assert!(r.iter().all(|r| r["ok"] == json!(true)), "{r:?}");
    assert_eq!(h.held.borrow().names(), ["control", "mouse_left"]);
    c.on_user_event(esc(1.0)).unwrap();
    // The first Esc while the agent holds keys is already a takeover: it lets go.
    let first = brain.expect("computer.input.nack");
    assert_eq!(first["scope"], json!("user-input"));
    assert_eq!(first["released"], json!(["control", "mouse_left"]));
    assert_eq!(c.on_user_event(esc(1.3)).unwrap(), Decision::KillAll);
    assert_eq!(brain.expect("computer.input.nack")["scope"], json!("escape"));
    assert!(h.held.borrow().is_empty());
    let posted = h.posted.borrow();
    let tail: Vec<String> = posted.iter().rev().take(2).map(|(_, e)| e.to_string()).collect();
    assert_eq!(
        tail,
        ["key_up control", "mouse_up left"],
        "button up, then the key, actually posted"
    );
}

#[test]
fn takeover_fires_while_a_batch_runs_and_the_rest_never_runs() {
    let (mut c, mut brain, h) = drive_session();
    // Nothing before c1; the user clicks before c2.
    c.set_user_monitor(monitor(vec![vec![], vec![CLICK]]));
    brain.say(
        "computer.commands",
        json!({"cmds": [cmd("c1", "hold shift"), cmd("c2", "press a"), cmd("c3", "press b")]}),
    );
    c.pump(T).unwrap();
    let nack = brain.expect("computer.input.nack");
    assert_eq!(
        nack,
        json!({"scope": "user-input", "cmd_ids": ["c2", "c3"], "released": ["shift"]})
    );
    let results = brain.expect("computer.command.results")["results"]
        .as_array()
        .unwrap()
        .clone();
    assert_eq!(results[0]["ok"], json!(true));
    for r in &results[1..] {
        assert_eq!(r["error"], json!("bad_command: interrupted by the user"));
    }
    let keys: Vec<String> = h.posted.borrow().iter().map(|(_, e)| e.to_string()).collect();
    assert_eq!(
        keys,
        ["key_down shift", "key_up shift"],
        "c2 and c3 never posted, shift let go"
    );
}

#[test]
fn escape_twice_mid_batch_stops_before_the_next_command_in_any_mode() {
    // Background: takeover is off, Esc twice still stops the batch at once.
    let (mut c, mut brain, h) = session(Mode::Background, true);
    c.capture_once().unwrap();
    while !brain.idle() {}
    c.set_user_monitor(monitor(vec![vec![], vec![esc(1.0), esc(1.2)]]));
    let bg = |id: &str, n: u32| json!({"cmd_id": id, "line": format!("click {n} {n}"), "frame_seq": 1, "mode": "background"});
    brain.say(
        "computer.commands",
        json!({"cmds": [bg("c1", 10), bg("c2", 20), bg("c3", 30)]}),
    );
    c.pump(T).unwrap();
    assert_eq!(
        brain.expect("computer.input.nack"),
        json!({"scope": "escape", "cmd_ids": ["c2", "c3"], "released": []})
    );
    let results = brain.expect("computer.command.results")["results"]
        .as_array()
        .unwrap()
        .clone();
    assert_eq!(
        results.iter().map(|r| r["ok"].as_bool().unwrap()).collect::<Vec<_>>(),
        [true, false, false]
    );
    assert!(c.stopped());
    assert_eq!(h.posted.borrow().len(), 3, "only c1's move, down and up");
    // Every later batch is refused.
    let r = command(&mut brain, &mut c, json!([bg("c4", 40)]));
    assert_eq!(r[0]["error"], json!("bad_command: stopped by the user"));
    assert_eq!(h.posted.borrow().len(), 3);
}

#[test]
fn the_runner_loop_sees_takeover_while_the_agent_holds_a_key() {
    // Between brain messages nothing is in flight; a held key still makes the agent busy.
    let (mut c, mut brain, h) = drive_session();
    command(&mut brain, &mut c, json!([cmd("c1", "hold control")]));
    c.set_user_monitor(monitor(vec![vec![CLICK]]));
    assert_eq!(c.poll_user().unwrap(), Decision::Interrupt);
    assert_eq!(brain.expect("computer.input.nack")["released"], json!(["control"]));
    assert!(h.held.borrow().is_empty());
    // Nothing held, nothing in flight: a click is the user's own business.
    c.set_user_monitor(monitor(vec![vec![CLICK]]));
    assert_eq!(c.poll_user().unwrap(), Decision::Ignore);
}

#[test]
fn background_mode_never_takes_over_but_esc_twice_still_stops() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    c.capture_once().unwrap();
    while !brain.idle() {}
    c.set_user_monitor(monitor(vec![vec![], vec![CLICK], vec![CLICK]]));
    let bg = |id: &str, line: &str| json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": "background"});
    let r = command(
        &mut brain,
        &mut c,
        json!([bg("c1", "click 10 10"), bg("c2", "click 20 20")]),
    );
    assert!(
        r.iter().all(|r| r["ok"] == json!(true)),
        "the user keeps working elsewhere: {r:?}"
    );
    assert_eq!(h.posted.borrow().len(), 6);
    c.set_user_monitor(monitor(vec![vec![esc(2.0), esc(2.2)]]));
    assert_eq!(c.poll_user().unwrap(), Decision::KillAll);
    assert!(c.stopped());
}

#[test]
fn a_failed_post_releases_and_so_do_release_all_and_exit() {
    let (mut c, mut brain, h) = drive_session();
    // Windows cuts the post short after the first event of `press control+c`.
    *h.fail_after.borrow_mut() = Some(1);
    let r = command(&mut brain, &mut c, json!([cmd("c1", "press control+c")]));
    assert_eq!(r[0]["ok"], json!(false));
    assert!(h.held.borrow().is_empty(), "control was let go");
    assert!(
        h.released.borrow().contains(&vec!["control".to_string()]),
        "{:?}",
        h.released.borrow()
    );
    assert_eq!(h.posted.borrow().last().unwrap().1.to_string(), "key_up control");
    // `release all` lets go of everything.
    command(&mut brain, &mut c, json!([cmd("c2", "hold shift")]));
    let r = command(&mut brain, &mut c, json!([cmd("c3", "release all")]));
    assert_eq!(r[0]["observed"]["released"], json!(["shift"]));
    // Exit (or an error unwinding the client) lets go too.
    command(&mut brain, &mut c, json!([cmd("c4", "hold option")]));
    drop(c);
    assert_eq!(h.released.borrow().last().unwrap(), &vec!["option".to_string()]);
    assert!(h.held.borrow().is_empty());
}

#[test]
fn a_blocked_release_keeps_held_for_drop_to_retry() {
    let (mut c, mut brain, h) = drive_session();
    command(&mut brain, &mut c, json!([cmd("c1", "hold control")]));
    assert_eq!(h.held.borrow().names(), ["control"]);
    // UIPI or a secure desktop refuses the release: nothing may be forgotten.
    *h.release_fails.borrow_mut() = 1;
    assert!(c.release_input().is_empty());
    assert_eq!(h.held.borrow().names(), ["control"], "refused release stays held");
    // Drop is the next attempt and can let it go once Windows allows it.
    drop(c);
    assert!(h.held.borrow().is_empty());
    assert_eq!(h.released.borrow().last().unwrap(), &vec!["control".to_string()]);
}

#[test]
fn a_cut_short_post_keeps_held_until_a_retry_succeeds() {
    let (mut c, mut brain, h) = drive_session();
    // The batch is cut after its first event, and both the post's own release
    // and the session's immediate retry are blocked (as under UIPI).
    *h.fail_after.borrow_mut() = Some(1);
    *h.release_fails.borrow_mut() = 2;
    let r = command(&mut brain, &mut c, json!([cmd("c1", "press control+c")]));
    assert_eq!(r[0]["ok"], json!(false));
    assert_eq!(
        h.held.borrow().names(),
        ["control"],
        "a refused release is not forgotten"
    );
    drop(c);
    assert!(h.held.borrow().is_empty());
    assert_eq!(h.released.borrow().last().unwrap(), &vec!["control".to_string()]);
}

#[test]
fn wait_actually_delays_before_it_is_acknowledged() {
    let (mut c, mut brain, h) = drive_session();
    let started = Instant::now();
    let r = command(&mut brain, &mut c, json!([cmd("c1", "wait 200")]));
    let elapsed = started.elapsed();
    assert!(
        elapsed >= Duration::from_millis(150),
        "wait 200 was acknowledged after {elapsed:?}"
    );
    assert!(elapsed < Duration::from_secs(5), "wait 200 took {elapsed:?}");
    assert_eq!(r[0]["observed"]["via"], json!("noop"));
    assert!(h.posted.borrow().is_empty());
}

#[test]
fn wait_still_delays_in_dry_run_and_posts_nothing() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    let started = Instant::now();
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "wait 60", "frame_seq": 1, "mode": "dry-run"}]),
    );
    assert!(started.elapsed() >= Duration::from_millis(40));
    assert_eq!(r[0]["observed"]["via"], json!("noop"));
    assert!(h.posted.borrow().is_empty());
}

#[test]
fn wait_is_interrupted_by_escape_twice() {
    // Background: single Esc is ignored, Esc twice kills the run and the
    // batch's remaining command never runs.
    let (mut c, mut brain, h) = session(Mode::Background, true);
    let bg = |id: &str, line: &str| json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": "background"});
    c.set_user_monitor(monitor(vec![vec![], vec![esc(1.0), esc(1.2)]]));
    let started = Instant::now();
    brain.say(
        "computer.commands",
        json!({"cmds": [bg("c1", "wait 5000"), bg("c2", "click 10 10")]}),
    );
    c.pump(T).unwrap();
    let elapsed = started.elapsed();
    assert!(
        elapsed < Duration::from_secs(1),
        "wait was not interrupted promptly: {elapsed:?}"
    );
    assert_eq!(
        brain.expect("computer.input.nack")["scope"],
        json!("escape"),
        "the interrupted wait sends its NACK"
    );
    let results = brain.expect("computer.command.results")["results"]
        .as_array()
        .unwrap()
        .clone();
    assert_eq!(results.len(), 2, "{results:?}");
    assert!(results.iter().all(|r| r["ok"] == json!(false)));
    assert!(
        results.iter().all(|r| r["error"]
            .as_str()
            .is_some_and(|e| e.contains("interrupted by the user"))),
        "{results:?}"
    );
    assert!(c.stopped());
    assert!(h.posted.borrow().is_empty(), "the command after the wait never ran");
}

#[test]
fn wait_stops_when_an_embedder_asks_the_run_to_stop() {
    use std::sync::Arc;
    use std::sync::atomic::{AtomicBool, Ordering};

    let (mut c, mut brain, h) = drive_session();
    let stop = Arc::new(AtomicBool::new(false));
    let flag = stop.clone();
    c.set_stop_flag(stop);
    // The --stdio bridge sets this from its stdin thread when Stop arrives.
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(30));
        flag.store(true, Ordering::Relaxed);
    });
    let started = Instant::now();
    brain.say(
        "computer.commands",
        json!({"cmds": [cmd("c1", "wait 5000"), cmd("c2", "press a")]}),
    );
    c.pump(T).unwrap();
    let elapsed = started.elapsed();
    assert!(
        elapsed < Duration::from_secs(1),
        "wait ignored the stop signal for {elapsed:?}"
    );
    let results = brain.expect("computer.command.results")["results"]
        .as_array()
        .unwrap()
        .clone();
    assert_eq!(results.len(), 2, "{results:?}");
    assert_eq!(results[0]["error"], json!("bad_command: stopped by the user"));
    assert_eq!(results[1]["error"], json!("bad_command: interrupted by the user"));
    assert!(
        !c.stopped(),
        "the embedder owns the stop; the session does not claim Esc twice"
    );
    assert!(h.posted.borrow().is_empty());
}

#[test]
fn open_is_planned_in_dry_run_and_never_leaves_the_target() {
    let open = |name: &str, mode: &str| json!([{"cmd_id": "c1", "line": format!("open \"{name}\""), "frame_seq": 1, "mode": mode}]);
    let (mut c, mut brain, _) = session(Mode::DryRun, false);
    let r = command(&mut brain, &mut c, open("Notepad", "dry-run"));
    assert_eq!(r[0]["observed"], json!({"via": "dry-run", "planned": ["open"]}));
    let (mut c, mut brain, h) = session(Mode::Background, true);
    let r = command(&mut brain, &mut c, open("Notepad", "background"));
    assert_eq!(r[0]["error"], json!("off_target_app"));
    let r = command(&mut brain, &mut c, open("fixtureapp.exe", "background"));
    assert_eq!(
        r[0]["error"],
        json!("bad_command: this client cannot open apps or folders yet")
    );
    assert!(h.posted.borrow().is_empty());
}

#[test]
fn client_state_never_names_another_app() {
    let (mut c, mut brain, _) = session(Mode::DryRun, true);
    let other = TargetBinding { pid: 7, start_time: 7 };
    c.send_state(vec![], Point { x: 1.0, y: 2.0 }, Some(other)).unwrap();
    assert_eq!(brain.expect("client.state")["frontmost_app"], Value::Null);
    c.send_state(vec![], Point { x: 1.0, y: 2.0 }, Some(APP)).unwrap();
    assert_eq!(brain.expect("client.state")["frontmost_app"], json!("FixtureApp"));
}

#[test]
fn draw_capability_overlay_secure_field_single_esc_and_audio() {
    use freefall_client_core::session::SessionEvent;
    use std::cell::RefCell;
    use std::rc::Rc;

    let (client_end, brain_end) = mem_pair();
    let (backends, h) = fakes::backends(Some(APP));
    h.tree.borrow_mut().push(AxNode {
        role: "field".into(),
        title: Some("Password".into()),
        secure: true,
        owner: Some(APP),
        rect: [100, 100, 120, 30],
        ..Default::default()
    });
    h.tree.borrow_mut().push(button("Submit", [300, 200, 80, 30], true));

    let mut cfg = ClientConfig::new("freefall-windows/0.1");
    cfg.mode = Mode::Guide;
    cfg.enable_draw = true;
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: APP,
        name: "FixtureApp".into(),
    };
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
    let mut c = Client::new(cfg, client_end, backends);
    let events: Rc<RefCell<Vec<String>>> = Rc::new(RefCell::new(Vec::new()));
    let ev_sink = events.clone();
    c.set_event_sink(Box::new(move |ev| match ev {
        SessionEvent::OverlayDraw(v) => ev_sink
            .borrow_mut()
            .push(format!("draw:{}", v["verb"].as_str().unwrap_or_default())),
        SessionEvent::OverlayClear { by } => ev_sink.borrow_mut().push(format!("clear:{by}")),
        _ => {}
    }));
    c.set_confirm_handler(Box::new(|r| r.confirm_id == "yes-1"));

    c.start(Duration::from_secs(1)).unwrap();
    let create = brain.expect("session.create");
    assert!(create["capabilities"].as_array().unwrap().contains(&json!("draw")));
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}

    // Draw over the Submit button (#1 because password field is excluded from table) succeeds in Guide mode,
    // while drawing over the secure field's rect fails closed with `draw_secure_field`.
    let el = json!({"table": "t1", "n": 1});
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "d1", "line": "box #1 \"Click\" @btn keep", "frame_seq": 1, "mode": "guide", "element": el},
            {"cmd_id": "d2", "line": "box 105 105 40 20", "frame_seq": 1, "mode": "guide"},
        ]),
    );
    assert_eq!(r[0]["observed"]["via"], json!("overlay"), "{r:?}");
    assert!(r[1]["error"].as_str().unwrap().contains("draw_secure_field"), "{r:?}");
    assert_eq!(events.borrow().as_slice(), ["draw:box"]);

    // Single Esc clears drawings and notifies the brain (`draw.event`), without killing the session.
    assert_eq!(c.on_user_event(esc(1.0)).unwrap(), Decision::Ignore);
    assert_eq!(brain.expect("draw.event"), json!({"kind": "cleared", "by": "user"}));
    assert!(!c.stopped());
    assert_eq!(events.borrow().as_slice(), ["draw:box", "clear:user"]);

    // Confirm handler respects caller decision.
    brain.say(
        "confirm.request",
        json!({"confirm_id": "yes-1", "summary": "ok?", "countdown_s": 5}),
    );
    c.pump(T).unwrap();
    assert_eq!(
        brain.expect("confirm.reply"),
        json!({"confirm_id": "yes-1", "approved": true})
    );

    // Audio streaming emits MediaKind::AudioIn (kind=2) + input.audio.end.
    c.send_audio_pcm(&vec![0u8; 3840]).unwrap();
    assert_eq!(brain.expect("media"), json!({"kind": 2, "seq": 1}));
    assert_eq!(brain.expect("media"), json!({"kind": 2, "seq": 2}));
    assert_eq!(brain.expect("input.audio.end"), json!({}));
}

#[test]
fn ink_draw_never_covers_a_password_field() {
    use freefall_client_core::session::SessionEvent;
    use std::cell::RefCell;
    use std::rc::Rc;

    let (client_end, brain_end) = mem_pair();
    let (backends, h) = fakes::backends(Some(APP));
    h.tree.borrow_mut().push(AxNode {
        role: "field".into(),
        title: Some("Password".into()),
        secure: true,
        owner: Some(APP),
        rect: [100, 100, 120, 30],
        ..Default::default()
    });
    h.tree.borrow_mut().push(button("Submit", [300, 200, 80, 30], true));

    let mut cfg = ClientConfig::new("freefall-windows/0.1");
    cfg.mode = Mode::Guide;
    cfg.enable_draw = true;
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: APP,
        name: "FixtureApp".into(),
    };
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
    let mut c = Client::new(cfg, client_end, backends);
    let events: Rc<RefCell<Vec<String>>> = Rc::new(RefCell::new(Vec::new()));
    let ev = events.clone();
    c.set_event_sink(Box::new(move |event| match event {
        SessionEvent::OverlayDraw(v) => ev
            .borrow_mut()
            .push(format!("draw:{}", v["verb"].as_str().unwrap_or_default())),
        SessionEvent::Error { code, .. } => ev.borrow_mut().push(format!("err:{code}")),
        _ => {}
    }));
    c.start(Duration::from_secs(1)).unwrap();
    brain.expect("session.create");
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}

    // Every ink.draw shape the mapper supports must be refused when it would
    // land on the secure field's frame (or start/end in it).
    for ink in [
        json!({"shape": "rect", "params": {"x": 110, "y": 110, "w": 30, "h": 10}}),
        json!({"shape": "circle", "params": {"x": 160, "y": 115, "r": 10}}),
        json!({"shape": "arrow", "params": {"x1": 10, "y1": 10, "x2": 160, "y2": 115}}),
        // Both endpoints outside the secure field, the line crosses it.
        json!({"shape": "arrow", "params": {"x1": 50, "y1": 80, "x2": 250, "y2": 150}}),
        json!({"shape": "line", "params": {"x1": 160, "y1": 115, "x2": 10, "y2": 10}}),
        json!({"shape": "text", "params": {"x": 110, "y": 110, "text": "password"}}),
    ] {
        brain.say("ink.draw", ink);
        c.pump(T).unwrap();
    }
    assert_eq!(
        events.borrow().iter().filter(|e| *e == "err:draw_secure_field").count(),
        6,
        "{:?}",
        events.borrow()
    );
    assert!(
        events.borrow().iter().all(|e| !e.starts_with("draw:")),
        "a secure ink shape was drawn: {:?}",
        events.borrow()
    );
    assert!(c.log.iter().any(|l| l.contains("draw_secure_field")), "{:?}", c.log);

    // Outside the secure field an ink.draw still reaches the overlay.
    brain.say(
        "ink.draw",
        json!({"shape": "rect", "params": {"x": 10, "y": 10, "w": 20, "h": 20}}),
    );
    c.pump(T).unwrap();
    assert_eq!(events.borrow().last().map(String::as_str), Some("draw:box"));
    // A circle that only borders the secure field is not over it.
    brain.say(
        "ink.draw",
        json!({"shape": "circle", "params": {"x": 40, "y": 40, "r": 10}}),
    );
    c.pump(T).unwrap();
    assert_eq!(events.borrow().last().map(String::as_str), Some("draw:circle"));
    // An arrow with both endpoints outside and no crossing is still allowed.
    brain.say(
        "ink.draw",
        json!({"shape": "arrow", "params": {"x1": 10, "y1": 10, "x2": 90, "y2": 90}}),
    );
    c.pump(T).unwrap();
    assert_eq!(events.borrow().last().map(String::as_str), Some("draw:arrow"));
    assert_eq!(events.borrow().len(), 9, "{:?}", events.borrow());
}

#[test]
fn draw_lines_crossing_a_secure_field_are_refused() {
    let (client_end, brain_end) = mem_pair();
    let (backends, h) = fakes::backends(Some(APP));
    let secure = |rect| AxNode {
        role: "field".into(),
        title: Some("Password".into()),
        secure: true,
        owner: Some(APP),
        rect,
        ..Default::default()
    };
    h.tree.borrow_mut().extend([
        secure([100, 100, 120, 30]),
        secure([260, 160, 30, 20]),
        button("Submit", [300, 200, 80, 30], true),
    ]);

    let mut cfg = ClientConfig::new("freefall-windows/0.1");
    cfg.mode = Mode::Guide;
    cfg.enable_draw = true;
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: APP,
        name: "FixtureApp".into(),
    };
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "freefall/0.2"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    brain.expect("session.create");
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}

    let line = |line: &str| json!({"cmd_id": line, "line": line, "frame_seq": 1, "mode": "guide"});
    let r = command(
        &mut brain,
        &mut c,
        json!([
            // Endpoints outside, segment crosses the first field.
            line("line 50 80 250 150"),
            line("arrow 50 80 250 150"),
            line("stroke 50 80 250 150"),
            line("pen 50 80 200 70"),
            // Outside and not crossing: still allowed.
            line("line 10 10 90 90"),
            line("pen 10 10 30 30"),
            // The arrow stem of element #1 (Submit) crosses the second field.
            json!({"cmd_id": "e1", "line": "arrow #1", "frame_seq": 1, "mode": "guide", "element": {"table": "t1", "n": 1}}),
        ]),
    );
    for i in [0, 1, 2, 3, 6] {
        assert!(
            r[i]["error"]
                .as_str()
                .is_some_and(|e| e.starts_with("draw_secure_field")),
            "case {i}: {}",
            r[i]
        );
    }
    for i in [4, 5] {
        assert_eq!(r[i]["observed"]["via"], json!("overlay"), "case {i}: {}", r[i]);
    }
}
