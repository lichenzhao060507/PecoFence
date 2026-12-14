//! Three logical streams, one process, one complete frame per JSON line.
//! Only explicitly tagged DeskPlan launchers share the process.
use super::*;
use std::{
    cell::RefCell,
    collections::HashMap,
    path::PathBuf,
    sync::{Arc, Mutex, Weak},
};

pub(super) fn kind(path: &Path) -> Option<&'static str> {
    let kind = match path.file_name()?.to_str()? {
        "focus.cmd" => "focus",
        "today.cmd" => "today",
        "clock.cmd" => "clock",
        _ => return None,
    };
    header(path)
        .lines()
        .any(|l| l.trim() == ":: pecofence.deskplan/1")
        .then_some(kind)
}

type Listeners = Arc<Mutex<HashMap<&'static str, Weak<Mutex<Display>>>>>;
struct Hub {
    process: Stream,
    listeners: Listeners,
}
thread_local! {
    static HOSTS:RefCell<HashMap<PathBuf,Weak<Hub>>>=RefCell::new(HashMap::new());
}

pub(super) struct Display {
    sink: Box<dyn Fn(StreamEvent) + Send>,
    pub last: String,
    pub preview: Option<Arc<mpsc::Sender<usize>>>,
}
impl Display {
    pub fn draw(&self, text: String) {
        (self.sink)(StreamEvent::Block(text))
    }
    pub fn restore(&mut self) {
        if self.preview.take().is_some() && !self.last.is_empty() {
            self.draw(self.last.clone());
        }
    }
}
fn deliver(listeners: &Listeners, event: StreamEvent) {
    match event {
        StreamEvent::Block(raw) => {
            let Ok((k, text)) = serde_json::from_str::<(String, String)>(&raw) else {
                return;
            };
            let display = listeners
                .lock()
                .unwrap()
                .get(k.as_str())
                .and_then(Weak::upgrade);
            if let Some(d) = display {
                let mut d = d.lock().unwrap();
                d.last = clean_to(&text, STREAM_MAX_LINES);
                if d.preview.is_none() {
                    d.draw(d.last.clone());
                }
            }
        }
        StreamEvent::Ended(_) => {
            for d in listeners
                .lock()
                .unwrap()
                .drain()
                .filter_map(|(_, d)| d.upgrade())
            {
                let mut d = d.lock().unwrap();
                d.preview = None;
                (d.sink)(StreamEvent::Ended(Outcome::NotStarted("DeskPlan".into())));
            }
        }
    }
}

pub(super) struct Panel {
    hub: Arc<Hub>,
    kind: &'static str,
    display: Arc<Mutex<Display>>,
    open: Option<bool>,
}
impl Panel {
    fn write(&self, line: &str) -> bool {
        self.hub
            .process
            .input
            .as_ref()
            .is_some_and(|tx| tx.send(format!("{}\t{}", self.kind, line)).is_ok())
    }
    pub fn action(&self, line: &str) -> bool {
        if line.contains(['\n', '\r', '\t']) {
            return false;
        }
        if self.kind == "focus" {
            let mut d = self.display.lock().unwrap();
            if line == "page-clip" || (line == "reload" && d.preview.is_some()) {
                let (tx, rx) = mpsc::channel();
                let tx = Arc::new(tx);
                d.preview = Some(tx.clone());
                let tx = Arc::downgrade(&tx);
                d.draw(history::screen(&d.last, &[], true, ""));
                let view = Arc::downgrade(&self.display);
                let notify = self.hub.process.input.clone();
                std::thread::spawn(move || history::show(view, tx, rx, notify));
                return true;
            }
            if line == "page-home" {
                d.restore();
            }
            if let Some(idx) = line.strip_prefix("recopy-") {
                return idx
                    .parse()
                    .ok()
                    .zip(d.preview.as_ref())
                    .is_some_and(|(i, tx)| tx.send(i).is_ok());
            }
        }
        self.write(line)
    }
    pub fn set_open(&mut self, open: bool) {
        if self.open != Some(open) {
            self.open = Some(open);
            self.write(if open { "@open" } else { "@rolled" });
        }
    }
}

pub(super) fn subscribe(
    path: &Path,
    env: &RunEnv,
    kind: &'static str,
    sink: impl Fn(StreamEvent) + Send + 'static,
) -> Result<Stream, Outcome> {
    let folder = path.parent().unwrap_or(Path::new(".")).to_owned();
    let hub = HOSTS.with(|hosts| -> Result<_, Outcome> {
        let mut hosts = hosts.borrow_mut();
        if let Some(h) = hosts
            .get(&folder)
            .and_then(Weak::upgrade)
            .filter(|h| h.process.running())
        {
            return Ok(h);
        }
        hosts.retain(|_, h| h.strong_count() > 0);
        let listeners = Listeners::default();
        let targets = listeners.clone();
        let process = Stream::process(path, env, true, move |e| deliver(&targets, e))?;
        let h = Arc::new(Hub { process, listeners });
        hosts.insert(folder, Arc::downgrade(&h));
        Ok(h)
    })?;
    let display = Arc::new(Mutex::new(Display {
        sink: Box::new(sink),
        last: String::new(),
        preview: None,
    }));
    hub.listeners
        .lock()
        .unwrap()
        .insert(kind, Arc::downgrade(&display));
    let panel = Panel {
        hub,
        kind,
        display,
        open: None,
    };
    panel.write("@attach");
    Ok(Stream {
        panel: Some(panel),
        job: None,
        input: None,
        _stop: None,
    })
}

#[test]
fn workspace_panel_frames_are_isolated() {
    let (tx, rx) = mpsc::channel();
    let view = Arc::new(Mutex::new(Display {
        sink: Box::new(move |e| tx.send(e).unwrap()),
        last: String::new(),
        preview: None,
    }));
    let listeners = Listeners::default();
    listeners
        .lock()
        .unwrap()
        .insert("focus", Arc::downgrade(&view));
    for raw in [r#"["today","other"]"#, r#"["focus","home"]"#] {
        deliver(&listeners, StreamEvent::Block(raw.into()));
    }
    assert_eq!(rx.try_recv().unwrap(), StreamEvent::Block("home".into()));
    view.lock().unwrap().preview = Some(Arc::new(mpsc::channel().0));
    deliver(
        &listeners,
        StreamEvent::Block(r#"["focus","updated"]"#.into()),
    );
    assert!(rx.try_recv().is_err());
    view.lock().unwrap().restore();
    assert_eq!(rx.try_recv().unwrap(), StreamEvent::Block("updated".into()));
}
