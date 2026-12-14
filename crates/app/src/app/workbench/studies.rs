use super::*;
pub(in crate::app) const SCENES: [(&str, &str); 6] = [
    ("daily", "日常 · 全部"),
    ("research", "科研"),
    ("study", "上课"),
    ("contest", "竞赛"),
    ("focus", "专注"),
    ("present", "演示 · 隐藏全部分区"),
];
pub(super) const SOURCE: u32 = 129;
pub(super) const PDF: u32 = 130;
pub(super) const MD: u32 = 131;
pub(super) const GROUP: u32 = 132;
pub(super) fn source(p: &str) -> PathBuf {
    let parent = Path::new(p).parent().unwrap_or(Path::new(""));
    if parent
        .file_name()
        .is_some_and(|s| s.eq_ignore_ascii_case("pdf") || s.eq_ignore_ascii_case("markdown"))
    {
        parent.parent().unwrap_or(parent).to_path_buf()
    } else {
        parent.to_path_buf()
    }
}
pub(super) fn source_name(dir: &Path) -> String {
    let mut parts = dir.ancestors().filter_map(|d| d.file_name()?.to_str());
    let first = parts.next().unwrap_or("本地");
    let name = if matches!(
        first,
        "文献" | "参考文献" | "文献库" | "英文文献" | "中文文献"
    ) {
        parts.next().unwrap_or(first)
    } else {
        first
    };
    if name.chars().count() > 12 {
        format!("{}…", name.chars().take(11).collect::<String>())
    } else {
        name.to_owned()
    }
}
fn format_path(p: &Path, ext: &str) -> Option<PathBuf> {
    let root = source(p.to_str()?);
    let file = p.file_name()?;
    [
        p.with_extension(ext),
        root.join(file).with_extension(ext),
        root.join(if ext == "pdf" { "PDF" } else { "Markdown" })
            .join(file)
            .with_extension(ext),
    ]
    .into_iter()
    .find(|candidate| candidate.is_file())
}
impl Library {
    pub(in crate::app) fn note_matches(&self, it: &pecofence_core::Item, q: &str) -> bool {
        if self.extra.notes.is_empty() {
            return false;
        }
        it.path()
            .and_then(|p| self.extra.notes.get(&key(p)))
            .is_some_and(|m| m.to_lowercase().contains(&q.to_lowercase()))
    }
}
impl App {
    pub(in crate::app) fn maintenance(&self, restore: bool) {
        use std::os::windows::process::CommandExt;
        let Some(dir) = self
            .state
            .config_path()
            .parent()
            .and_then(|p| p.parent())
            .map(Path::to_owned)
        else {
            return;
        };
        let script = dir.join("maintenance.py");
        if !script.is_file()
            || std::process::Command::new("pythonw.exe")
                .args(["-I", "-B", "-X", "utf8"])
                .arg(script)
                .arg(if restore { "restore" } else { "backup" })
                .creation_flags(0x08000000)
                .spawn()
                .is_err()
        {
            self.settings_error("请检查便携目录中的 maintenance.py 和 Python 环境");
        }
    }
    pub(in crate::app) fn change_scene(&mut self, scene: &str) {
        if self.peek.is_some() {
            self.end_peek_now();
        }
        let wanted = match scene {
            "study" => &["课程", "下载"][..],
            "research" => &["科研", "最近文献"][..],
            "contest" => &["竞赛", "下载"][..],
            _ => &[],
        };
        let selected: Vec<_> = self
            .state
            .fences()
            .iter()
            .filter(|f| wanted.contains(&f.title.as_str()))
            .map(|f| f.id)
            .collect();
        for id in selected {
            self.state.set_active_tab(self.state.host_of(id), id);
        }
        self.resync_windows();
    }
    pub(super) fn study_actions(&self, menu: &PopupMenu, fence: FenceId, path: &str) {
        let active = self.state.active_tab_of(self.state.host_of(fence));
        let template = self
            .state
            .smart_spec(active)
            .and_then(|s| s.template.as_deref());
        if !matches!(template, Some("papers" | "recentPapers")) {
            return;
        }
        let p = Path::new(path);
        menu.item(PDF, "打开 PDF 原文", false, format_path(p, "pdf").is_none());
        menu.item(
            MD,
            "打开 Markdown 笔记",
            false,
            format_path(p, "md").is_none(),
        );
        if template == Some("papers") {
            let grouped = self.state.config.settings.workbench.group_sources;
            menu.item(GROUP, "按来源分组", grouped, false);
            if grouped {
                menu.item(
                    SOURCE,
                    if self.workbench.collapsed.contains(&source(path)) {
                        "展开这个来源"
                    } else {
                        "收起这个来源"
                    },
                    false,
                    false,
                );
            }
        }
    }
    pub(super) fn study_action(&mut self, cmd: u32, path: &str) {
        if cmd == GROUP {
            let mut new = self.state.config.settings.clone();
            new.workbench.group_sources = !new.workbench.group_sources;
            self.apply_settings(new, "paper menu");
            self.push_settings_state();
        } else if cmd == SOURCE {
            let folder = source(path);
            if !self.workbench.collapsed.remove(&folder) {
                self.workbench.collapsed.insert(folder);
            }
            self.refresh_all();
            for id in self.fences.keys().copied().collect::<Vec<_>>() {
                self.apply_portal_deco(id);
            }
        } else if let Some(other) =
            format_path(Path::new(path), if cmd == PDF { "pdf" } else { "md" })
        {
            self.workbench.launching.insert(other.clone());
            self.start_launch(None, other, false, None);
        }
    }
    pub(in crate::app) fn after_study_launch(&mut self, path: &Path, ok: bool) {
        if self.workbench.launching.remove(path) && ok {
            self.record_paper(&path.to_string_lossy());
        }
    }
    pub(super) fn record_paper(&mut self, path: &str) {
        let opts = &self.state.config.settings.workbench;
        if !(opts.papers && opts.recent) {
            return;
        }
        let first = self.workbench.extra.read_papers.insert(paper_id(path));
        remember(&mut self.workbench.extra.reading, path.to_string());
        self.save_library();
        self.refresh_collections(true);
        if first {
            self.refresh_all();
        }
    }
}
#[test]
fn workspace_versions() {
    let dir = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
    std::fs::create_dir_all(dir.join("PDF")).unwrap();
    let pdf = dir.join("PDF/paper.pdf");
    let md = dir.join("paper.md");
    for p in [&pdf, &md] {
        std::fs::write(p, []).unwrap();
    }
    assert_eq!(format_path(&pdf, "md"), Some(md.clone()));
    assert_eq!(format_path(&md, "pdf"), Some(pdf.clone()));
    for p in [pdf, md] {
        std::fs::remove_file(p).unwrap();
    }
    std::fs::remove_dir(dir.join("PDF")).unwrap();
    std::fs::remove_dir(dir).unwrap();
}

#[test]
fn workspace_scene_visibility_and_tags() {
    let mut settings = pecofence_core::workbench::Workbench::default();
    assert_eq!(settings.color(0), None);
    assert_eq!(settings.color(2), Some([137, 184, 226]));
    settings.tag_colors[1] = "#aBcD01".into();
    assert_eq!(settings.color(2), Some([171, 205, 1]));
    let titles = [
        "常用 App",
        "AI 工具",
        "课程",
        "番茄钟",
        "下载",
        "今日日程",
        "收藏夹",
        "磁盘空间",
        "竞赛",
        "任务焦点",
        "最近文献",
        "连玉君 Stata",
    ];
    for ((scene, _), count) in SCENES.iter().zip([12, 6, 5, 6, 2, 0]) {
        settings.scene = scene.to_string();
        assert_eq!(
            titles.iter().filter(|title| settings.shows(title)).count(),
            count,
            "{scene}"
        );
    }
}

pub(super) fn paper_id(path: &str) -> String {
    let p = Path::new(path);
    key(&source(path)
        .join(p.file_stem().unwrap_or_default())
        .to_string_lossy())
}
impl Library {
    pub(in crate::app) fn unread(&self, p: &str) -> bool {
        !self.extra.read_papers.contains(&paper_id(p))
    }
}
#[test]
fn workspace_paper_status() {
    assert_eq!(paper_id("D:/One/PDF/A.pdf"), paper_id("d:/one/a.md"));
    assert_ne!(paper_id("D:/One/a.pdf"), paper_id("D:/Two/a.pdf"));
}
