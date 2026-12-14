//! User-initiated Windows history. Contents never enter the widget subprocess.
use super::{deskplan::Display, *};
use std::sync::{Arc, LazyLock, Mutex, Weak};
use windows::{ApplicationModel::DataTransfer::*, Graphics::Imaging::*, core::Result};

fn snippet(s: &str) -> String {
    static SECRET: LazyLock<regex::Regex> = LazyLock::new(|| {
        regex::Regex::new(
        r"(?i)密码|验证码|口令|密钥|password|passcode|token|secret|api[_ -]?key|bearer|otp|sk-|://[^/ ]+:[^/ ]+@|(?:^|[^0-9])\d{4,8}(?:$|[^0-9])|(?:\d[ -]?){13,}|[a-z0-9_+/=-]{32,}").unwrap()
    });
    let raw = s.chars().take(512).collect::<String>();
    if SECRET.is_match(&raw) {
        return "敏感内容已隐藏".into();
    }
    let mut text = raw
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .replace('|', "｜")
        .replace(':', "：")
        .replace('"', "”")
        .replace(['§', '\x1b'], " ");
    if text.is_empty() {
        return "空白内容".into();
    }
    if let Some((end, _)) = text.char_indices().nth(94) {
        text.truncate(end);
        text.push('…');
    }
    text
}

fn thumbnail(data: &DataPackageView, path: &Path) -> Result<String> {
    let source = data.GetBitmapAsync()?.join()?.OpenReadAsync()?.join()?;
    let decoder = BitmapDecoder::CreateAsync(&source)?.join()?;
    let (w, h) = (decoder.PixelWidth()?, decoder.PixelHeight()?);
    let scale = (192.0 / w as f64).min(104.0 / h as f64).min(1.0);
    let (x, y) = (
        ((w as f64 * scale).round() as u32).max(1),
        ((h as f64 * scale).round() as u32).max(1),
    );
    let transform = BitmapTransform::new()?;
    transform.SetScaledWidth(x)?;
    transform.SetScaledHeight(y)?;
    let px = decoder
        .GetPixelDataTransformedAsync(
            BitmapPixelFormat::Bgra8,
            BitmapAlphaMode::Straight,
            &transform,
            ExifOrientationMode::IgnoreExifOrientation,
            ColorManagementMode::DoNotColorManage,
        )?
        .join()?
        .DetachPixelData()?;
    if px.len() != (x * y * 4) as usize
        || pecofence_platform::clipboard::save_png(path, x, y, &px).is_err()
    {
        return Err(windows::core::Error::empty());
    }
    Ok(format!("{w} × {h}"))
}

fn row(item: &ClipboardHistoryItem, i: usize, path: &Path) -> Result<String> {
    let data = item.Content()?;
    let mut image = String::new();
    let label = if data.Contains(&StandardDataFormats::Text()?)? {
        snippet(&data.GetTextAsync()?.join()?.to_string_lossy())
    } else if data.Contains(&StandardDataFormats::Bitmap()?)? {
        let label = thumbnail(&data, path)?;
        image = format!(
            " | color=#F2F3F5 action=recopy-{i} image=\"{}\" width=116 height=64 :: ",
            path.display()
        );
        label
    } else {
        "暂不支持预览".into()
    };
    let time = pecofence_platform::fileinfo::format_local_timestamp(
        item.Timestamp()?.UniversalTime / 10_000_000 - 11_644_473_600,
    );
    let stamp = time.get(5..16).unwrap_or("").replace(':', "：");
    Ok(format!(
        ":: {image}{label} | color=#F2F3F5 action=recopy-{i} fill=true tooltip=\"{label}\" :: {stamp} | color=#BDDCEB action=recopy-{i}"
    ))
}

pub(super) fn screen(home: &str, rows: &[String], busy: bool, message: &str) -> String {
    let mut text = format!(
        ":: 任务焦点 | color=#C4D2EF action=page-home bold=true :: 剪贴板历史 | color=#BFE1D8 action=page-clip checked=true bold=true\n | pane=clip hidden=true\n---\n:: 剪贴板  {} | color=#C4D2EF fill=true :: 刷新 | color=#BFE1D8 action=reload bold=true :: 收起 | color=#B8BEC7 action=page-home bold=true",
        rows.len()
    );
    for r in rows {
        text.push('\n');
        text.push_str(r);
    }
    if busy {
        text.push_str("\n读取中… | color=#B8BEC7");
    } else if !message.is_empty() {
        text.push_str(&format!("\n{message} | color=#F0D5C0"));
    } else if rows.is_empty() {
        text.push_str("\n暂无可显示的条目。 | color=#B8BEC7");
    }
    if let Some(s) = home.lines().find(|l| l.starts_with("@summary ")) {
        text.push('\n');
        text.push_str(s);
    }
    text
}

fn items() -> Result<Vec<ClipboardHistoryItem>> {
    let result = Clipboard::GetHistoryItemsAsync()?.join()?;
    if result.Status()? != ClipboardHistoryItemsResultStatus::Success {
        return Err(windows::core::Error::empty());
    }
    let list = result.Items()?;
    (0..list.Size()?.min(20)).map(|i| list.GetAt(i)).collect()
}

pub(super) fn show(
    view: Weak<Mutex<Display>>,
    token: Weak<mpsc::Sender<usize>>,
    rx: mpsc::Receiver<usize>,
    notify: Option<mpsc::Sender<String>>,
) {
    let started = Instant::now();
    let active = |f: &dyn Fn(&mut Display)| {
        let Some(d) = view.upgrade() else {
            return false;
        };
        let mut d = d.lock().unwrap();
        if !d
            .preview
            .as_ref()
            .is_some_and(|p| Weak::ptr_eq(&Arc::downgrade(p), &token))
        {
            return false;
        }
        f(&mut d);
        true
    };
    let dir = std::env::temp_dir().join(format!("PecoPreview-{}", uuid::Uuid::new_v4()));
    let _sta = pecofence_platform::com::StaGuard::init();
    let history = items();
    let mut rows = Vec::new();
    let mut click = None;
    if let Ok(entries) = &history {
        if entries.is_empty() {
            active(&|d| d.draw(screen(&d.last, &[], false, "")));
        }
        let created = std::fs::create_dir(&dir).is_ok();
        for (i, entry) in entries.iter().enumerate() {
            if token.strong_count() == 0 || started.elapsed() >= Duration::from_secs(45) {
                break;
            }
            if let Ok(idx) = rx.try_recv() {
                click = Some(idx);
                break;
            }
            let path = dir.join(format!("{i}.png"));
            rows.push(
                row(entry, i, if created { &path } else { Path::new("") })
                    .unwrap_or_else(|_| format!("预览不可用 | action=recopy-{i}")),
            );
            let more = i + 1 < entries.len();
            if (i % 3 == 0 || !more) && !active(&|d| d.draw(screen(&d.last, &rows, more, ""))) {
                break;
            }
        }
        if token.strong_count() > 0 {
            click = click.or_else(|| {
                rx.recv_timeout(Duration::from_secs(45).saturating_sub(started.elapsed()))
                    .ok()
            });
        }
        if created {
            for i in 0..rows.len() {
                let _ = std::fs::remove_file(dir.join(format!("{i}.png")));
            }
            let _ = std::fs::remove_dir(&dir);
        }
    } else if active(&|d| {
        d.draw(screen(
            &d.last,
            &[],
            false,
            "系统历史不可用，请检查 Windows 剪贴板历史开关。",
        ))
    }) {
        let _ = rx.recv_timeout(Duration::from_secs(45).saturating_sub(started.elapsed()));
    }
    if let (Some(idx), Ok(entries)) = (click, history)
        && token.strong_count() > 0
        && let Some(item) = entries.get(idx)
    {
        let success =
            Clipboard::SetHistoryItemAsContent(item) == Ok(SetHistoryItemAsContentStatus::Success);
        if let Some(tx) = notify {
            let _ = tx.send(format!(
                "focus\t{}",
                if success { "@copied" } else { "@expired" }
            ));
        }
    }
    active(&|d| d.restore());
}
#[test]
fn workspace_clipboard_text() {
    assert_eq!(snippet("123456"), "敏感内容已隐藏");
    assert_eq!(snippet("hello\n| action=go"), "hello ｜ action=go");
    assert_eq!(snippet("测试"), "测试");
}
#[test]
#[ignore = "Local Windows session only. Checks previews without logging contents or copying."]
fn workspace_history_live() {
    let _sta = pecofence_platform::com::StaGuard::init().unwrap();
    let history = items().unwrap();
    let p = std::env::temp_dir().join(format!("test-{}.png", uuid::Uuid::new_v4()));
    for (i, item) in history.iter().enumerate() {
        assert!(row(item, i, &p).is_ok());
        let _ = std::fs::remove_file(&p);
    }
}
