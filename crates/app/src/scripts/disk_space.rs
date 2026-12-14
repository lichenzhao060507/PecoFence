//! Capacity only. No directory enumeration, external shell or network volumes.
use super::*;
use pecofence_platform::sysinfo::{Drive, local_drives};

pub(crate) fn matches(path: &Path) -> bool {
    path.file_name().is_some_and(|n| n == "disk-space.ps1")
        && std::fs::read_to_string(path).is_ok_and(|s| {
            s.replace("\r\n", "\n").trim()
                == include_str!("disk-space.ps1").replace("\r\n", "\n").trim()
        })
}
fn screen(drives: &[Drive]) -> String {
    const GIB: f64 = 1073741824.;
    let mut rows = Vec::new();
    let mut summary = Vec::new();
    for d in drives.iter().filter(|d| d.size > 0) {
        let free = d.free.min(d.size) as f64;
        let pct = 100. * free / d.size as f64;
        let color = if pct < 10. {
            "#E5AB99"
        } else if pct < 20. {
            "#E3C491"
        } else {
            "#A6CEC0"
        };
        let letter = d.letter;
        if summary.len() < 4 {
            summary.push(format!("{letter} {pct:.0}%"));
        }
        rows.push(format!("{letter} 盘    可用 {:.1} / {:.1} GiB    ·    {pct:.1}% | open={letter}:\\ color={color} tooltip=打开{letter}盘",free/GIB,d.size as f64/GIB));
    }
    if rows.is_empty() {
        "没有可读的本地磁盘".into()
    } else {
        let more = if rows.len() > summary.len() {
            format!(" +{}", rows.len() - summary.len())
        } else {
            String::new()
        };
        rows.push(format!(
            "@summary 可用 {}{more} | hidden=true",
            summary.join("  ")
        ));
        rows.join("\n")
    }
}
pub(super) fn start(
    on_event: impl Fn(StreamEvent) + Send + 'static,
    enabled: bool,
) -> Result<Stream, Outcome> {
    let (stop, stopped) = mpsc::channel::<()>();
    std::thread::Builder::new()
        .name("pecofence-disk-space".into())
        .spawn(move || {
            if !enabled {
                on_event(StreamEvent::Block(clean(
                    "已暂停，可在「设置 → 工作台」中恢复。",
                )));
                return;
            }
            loop {
                on_event(StreamEvent::Block(clean(&screen(&local_drives()))));
                if !matches!(
                    stopped.recv_timeout(Duration::from_secs(60)),
                    Err(mpsc::RecvTimeoutError::Timeout)
                ) {
                    break;
                }
            }
        })
        .map_err(|e| Outcome::NotStarted(e.to_string()))?;
    Ok(Stream {
        panel: None,
        job: None,
        input: None,
        _stop: Some(stop),
    })
}
#[test]
fn workspace_disk_warning() {
    let s = screen(&[
        Drive {
            letter: 'C',
            size: 100,
            free: 9,
        },
        Drive {
            letter: 'D',
            size: 100,
            free: 70,
        },
    ]);
    assert_eq!(s.lines().count(), 3);
    assert!(s.ends_with("@summary 可用 C 9%  D 70% | hidden=true"));
    assert!(
        s.contains("9.0%") && s.contains("#E5AB99") && s.contains("70.0%") && s.contains("#A6CEC0")
    );
}
