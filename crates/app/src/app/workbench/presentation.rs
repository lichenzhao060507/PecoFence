use super::*;
use pecofence_core::{Fence, Item};
pub(super) fn paper_key(i: &Item) -> (String, u64) {
    (
        i.path()
            .and_then(|p| Path::new(p).file_name())
            .map(|n| n.to_string_lossy().to_lowercase())
            .unwrap_or_else(|| i.display_name.to_lowercase()),
        i.size,
    )
}
fn title(raw: &str) -> String {
    let stem = Path::new(raw)
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or(raw);
    let mut text = stem.trim();
    if let Some((label, rest)) = text.split_once("--")
        && label.contains("文献")
    {
        text = rest.trim_start_matches('-');
    }
    let mut parts = text.splitn(3, ' ');
    if let (Some(n), Some(method), Some(rest)) = (parts.next(), parts.next(), parts.next())
        && (2..=4).contains(&n.len())
        && n.bytes().all(|b| b.is_ascii_digit())
        && method.chars().count() < 40
        && (method.contains('+')
            || method
                .chars()
                .any(|c| ('\u{4e00}'..='\u{9fff}').contains(&c)))
        && rest.chars().count() >= 8
    {
        text = rest;
    }
    if text.is_empty() {
        return raw.to_owned();
    }
    text.trim().to_owned()
}
fn paper_mode(f: &Fence, options: &pecofence_core::workbench::Workbench) -> (bool, bool) {
    let template = f.smart.as_ref().and_then(|s| s.template.as_deref());
    (
        matches!(template, Some("papers" | "recentPapers")),
        template == Some("papers") && options.group_sources,
    )
}
impl Library {
    pub(super) fn pinned(&self, path: &str) -> bool {
        !self.extra.pins.is_empty() && self.extra.pins.contains(&key(path))
    }
    pub(in crate::app) fn visible_count<'a>(
        &self,
        items: impl Iterator<Item = &'a Item>,
        f: &Fence,
        options: &pecofence_core::workbench::Workbench,
    ) -> usize {
        let (papers, group) = paper_mode(f, options);
        if group {
            let mut seen = HashSet::new();
            return items
                .filter(|it| {
                    let folder = studies::source(it.path().unwrap_or(""));
                    !self.collapsed.contains(&folder) || seen.insert(folder)
                })
                .count();
        }
        if papers && options.fold_papers {
            let mut seen = HashSet::new();
            return items
                .filter(|it| {
                    let k = paper_key(it);
                    self.unfolded.contains(&k) || seen.insert(k)
                })
                .count();
        }
        items.count()
    }

    pub(in crate::app) fn displays<'a>(
        &self,
        mut items: Vec<&'a Item>,
        f: &Fence,
        options: &pecofence_core::workbench::Workbench,
    ) -> Vec<(&'a Item, Option<String>, Option<String>)> {
        let template = f.smart.as_ref().and_then(|s| s.template.as_deref());
        let (papers, group) = paper_mode(f, options);
        let mut totals = HashMap::new();
        if group {
            for it in &items {
                *totals
                    .entry(studies::source(it.path().unwrap_or("")))
                    .or_insert(0usize) += 1;
            }
        }
        let tags = template == Some("tagged");
        if !self.extra.pins.is_empty() || tags {
            items.sort_by_cached_key(|it| {
                let p = it.path().unwrap_or("");
                (!self.pinned(p), if tags { self.tag(p) } else { 0 })
            });
        }
        if group {
            items.sort_by_cached_key(|it| studies::source(it.path().unwrap_or("")));
        }
        let mut counts = HashMap::new();
        if papers && options.fold_papers && !group {
            for it in &items {
                *counts.entry(paper_key(it)).or_insert(0usize) += 1;
            }
        }
        let extra = &self.extra;
        let metadata =
            !extra.pins.is_empty() || !extra.notes.is_empty() || !extra.deadlines.is_empty();
        if !metadata && !papers && !tags {
            return items.into_iter().map(|it| (it, None, None)).collect();
        }
        items
            .into_iter()
            .filter_map(|it| {
                let p = it.path().unwrap_or("");
                let path_key = metadata.then(|| key(p));
                let pin = path_key.as_ref().is_some_and(|k| extra.pins.contains(k));
                let memo = path_key.as_ref().and_then(|k| extra.notes.get(k));
                let due = path_key.as_ref().and_then(|k| extra.deadlines.get(k));
                if !papers && !tags && !pin && memo.is_none() && due.is_none() {
                    return Some((it, None, None));
                }
                let mut text = String::new();
                let mut detail = String::new();
                if group {
                    let folder = studies::source(p);
                    let closed = self.collapsed.contains(&folder);
                    if let Some(count) = totals.remove(&folder) {
                        text.push_str(&format!(
                            "{} {} · {}  ",
                            if closed { "▸" } else { "▾" },
                            studies::source_name(&folder),
                            count
                        ));
                    } else if closed {
                        return None;
                    } else {
                        text.push('　');
                    }
                }
                if let Some(date) = due {
                    text.push_str(&format!("〔{date}〕 "));
                }
                if pin {
                    text.push_str("↑ ");
                }
                if tags {
                    if let Some(name) = options.tag_names.get(self.tag(p).wrapping_sub(1) as usize)
                    {
                        text.push_str(name);
                        text.push_str("  ");
                    }
                }
                if !counts.is_empty() {
                    let k = paper_key(it);
                    let n = counts.get_mut(&k)?;
                    if *n == 0 {
                        return None;
                    }
                    if *n > 1 {
                        if !self.unfolded.contains(&k) {
                            text.push_str(&format!("×{n}  "));
                            *n = 0;
                            detail.push_str("同名同大小候选，右键展开各路径\n");
                        } else if let Some(folder) = Path::new(p).parent() {
                            let short = folder
                                .ancestors()
                                .filter_map(|p| p.file_name()?.to_str())
                                .filter(|s| !s.eq_ignore_ascii_case("pdf") && *s != "文献")
                                .take(2)
                                .collect::<Vec<_>>();
                            text.push_str(&format!("〔{}〕 ", short.join(" / ")));
                        }
                    }
                }
                if papers {
                    detail.push_str(p);
                }
                if let Some(note) = memo {
                    if !detail.is_empty() {
                        detail.push('\n');
                    }
                    detail.push_str(&format!("备注 · {note}"));
                    let preview = note.chars().take(12).collect::<String>();
                    let suffix = if note.len() > preview.len() {
                        "…"
                    } else {
                        ""
                    };
                    text.push_str(&format!("〔{preview}{suffix}〕 "));
                }
                if papers && options.short_titles {
                    text.push_str(&title(
                        Path::new(p)
                            .file_name()
                            .and_then(|s| s.to_str())
                            .unwrap_or(&it.display_name),
                    ));
                } else {
                    text.push_str(&it.display_name)
                }
                Some((it, Some(text), (!detail.is_empty()).then_some(detail)))
            })
            .collect()
    }
}
#[test]
fn workspace_titles() {
    assert_eq!(
        title("51 情景分析+预测 Beyond PUE and efficiency.pdf"),
        "Beyond PUE and efficiency"
    );
    assert_eq!(title("参考文献---参考标题.pdf"), "参考标题");
    assert_eq!(title("Research in 2024.pdf"), "Research in 2024");
}

#[test]
fn workspace_fold_and_pin() {
    use pecofence_core::{Anchor, FenceKind, IconKey, ItemKey, NormGeometry, Origin};
    let item = |path: &str, size| Item {
        id: uuid::Uuid::new_v4(),
        key: ItemKey::from_path(path),
        origin: Origin::Namespace,
        display_name: "Paper.pdf".into(),
        file_id: None,
        created: 0,
        mtime: 0,
        is_folder: false,
        attrs: 0,
        icon_key: IconKey::ByExt("pdf".into()),
        orphaned_since: None,
        size,
        open_count: 0,
        last_opened: None,
        path: Some(path.into()),
    };
    let a = item(r"D:\One\Paper.pdf", 40);
    let b = item(r"D:\Two\Paper.pdf", 40);
    let c = item(r"D:\Three\Paper.pdf", 50);
    let mut lib = Library::load(std::env::temp_dir().join(uuid::Uuid::new_v4().to_string()));
    lib.extra.pins.insert(key(b.path().unwrap()));
    let mut fence = Fence::new(
        "papers",
        FenceKind::Virtual,
        NormGeometry {
            monitor: String::new(),
            x: 0.,
            y: 0.,
            w: 300.,
            h: 200.,
            work_w: 900.,
            work_h: 600.,
            anchor: Anchor::LeftTop,
        },
    );
    fence.smart = Some(pecofence_core::smart::SmartSpec {
        template: Some("papers".into()),
        ..Default::default()
    });
    let opts = Default::default();
    let flat = lib.displays(vec![&a, &b, &c], &fence, &opts);
    assert_eq!(flat.len(), 2);
    assert_eq!(
        lib.visible_count([&a, &b, &c].into_iter(), &fence, &opts),
        flat.len()
    );
    assert_eq!(flat[0].0.id, b.id);
    assert!(flat[0].1.as_ref().unwrap().contains("×2"));
    let mut grouped = opts.clone();
    grouped.group_sources = true;
    let d = item(r"D:\One\PDF\Other.pdf", 20);
    let grouped_items = lib.displays(vec![&a, &b, &c, &d], &fence, &grouped);
    assert_eq!(grouped_items.len(), 4);
    assert!(grouped_items[0].1.as_ref().unwrap().contains("One · 2"));
    lib.collapsed.insert(studies::source(a.path().unwrap()));
    assert_eq!(
        lib.displays(vec![&a, &b, &c, &d], &fence, &grouped).len(),
        3
    );
    assert_eq!(
        lib.visible_count([&a, &b, &c, &d].into_iter(), &fence, &grouped),
        3
    );
    lib.extra
        .notes
        .insert(key(d.path().unwrap()), "HELLO 复核".into());
    assert!(lib.note_matches(&d, "hello"));
    assert!(!lib.note_matches(&b, "复核"));
    lib.unfolded.insert(paper_key(&a));
    assert_eq!(
        lib.visible_count([&a, &b, &c].into_iter(), &fence, &opts),
        3
    );
    assert_eq!(lib.displays(vec![&a, &b, &c], &fence, &opts).len(), 3);
}
