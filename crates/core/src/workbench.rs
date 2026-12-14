//! Preferences shared by the fork. Personal file paths never enter this settings block.
use crate::Layout;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[cfg_attr(feature = "schema", derive(schemars::JsonSchema))]
#[serde(default, rename_all = "camelCase")]
pub struct Workbench {
    pub scene: String,
    pub tag_names: [String; 3],
    pub tag_colors: [String; 3],
    pub group_sources: bool,
    pub smart_opacity: bool,
    pub quiet_header: bool,
    pub favorites: bool,
    pub recent: bool,
    pub tags: bool,
    pub disk_space: bool,
    pub papers: bool,
    pub fold_papers: bool,
    pub short_titles: bool,
    pub aged_downloads: bool,
    pub large_files: bool,
    pub header_activity: bool,
    pub incremental: bool,
    pub sync_displays: bool,
    /// Reuse each saved screen arrangement instead of carrying the last desktop over.
    pub independent_layouts: bool,
    pub mirror_widgets: bool,
    /// Display-only fence ID to script owner ID. No script path is copied to a mirror.
    pub mirror_sources: std::collections::BTreeMap<crate::FenceId, crate::FenceId>,
}
impl Default for Workbench {
    fn default() -> Self {
        Self {
            scene: "daily".into(),
            tag_names: ["待处理".into(), "进行中".into(), "已完成".into()],
            tag_colors: ["#E7BF7D".into(), "#89B8E2".into(), "#85C7A7".into()],
            group_sources: false,
            smart_opacity: true,
            quiet_header: true,
            favorites: true,
            recent: true,
            tags: true,
            disk_space: true,
            papers: true,
            fold_papers: true,
            short_titles: true,
            aged_downloads: true,
            large_files: true,
            header_activity: true,
            incremental: true,
            sync_displays: false,
            independent_layouts: false,
            mirror_widgets: false,
            mirror_sources: Default::default(),
        }
    }
}

impl Workbench {
    pub fn color(&self, tag: u8) -> Option<[u8; 3]> {
        let value = self
            .tag_colors
            .get(tag.checked_sub(1)? as usize)?
            .strip_prefix('#')?;
        if value.len() != 6 {
            return None;
        }
        let rgb = u32::from_str_radix(value, 16).ok()?;
        Some([(rgb >> 16) as u8, (rgb >> 8) as u8, rgb as u8])
    }
    pub fn shows(&self, title: &str) -> bool {
        match self.scene.as_str() {
            "present" => false,
            "study" => matches!(
                title,
                "课程"
                    | "大学"
                    | "雅思"
                    | "下载"
                    | "今日日程"
                    | "连玉君 Stata"
                    | "机器学习讲义"
                    | "番茄钟"
            ),
            "research" => matches!(
                title,
                "科研"
                    | "竞赛"
                    | "最近文献"
                    | "最近阅读"
                    | "AI 工具"
                    | "任务焦点"
                    | "番茄钟"
                    | "连玉君 Stata"
                    | "机器学习讲义"
            ),
            "contest" => matches!(
                title,
                "竞赛" | "科研" | "AI 工具" | "任务焦点" | "今日日程" | "番茄钟" | "下载"
            ),
            "focus" => matches!(title, "番茄钟" | "任务焦点"),
            _ => true,
        }
    }
    pub fn enabled(&self, template: Option<&str>) -> bool {
        match template {
            Some("papers") => self.papers,
            Some("agedDownloads") => self.aged_downloads,
            Some("allDrives") => self.large_files,
            Some("favorites") => self.favorites,
            Some("tagged") => self.tags,
            Some("recentFiles") => self.recent,
            Some("recentPapers") => self.recent && self.papers,
            _ => true,
        }
    }
}

/// Update existing peers only. Never transplant coordinates, tab membership, or files.
pub fn sync_views(layouts: &mut [Layout], current: usize) {
    if layouts.len() < 2 || current >= layouts.len() {
        return;
    }
    let (before, rest) = layouts.split_at_mut(current);
    let (active, after) = rest.split_first_mut().unwrap();
    for layout in before.iter_mut().chain(after) {
        for dest in &mut layout.fences {
            let Some(src) = active
                .fences
                .iter()
                .find(|f| f.id == dest.id && f.kind == dest.kind)
            else {
                continue;
            };
            dest.view.clone_from(&src.view);
            dest.appearance.clone_from(&src.appearance);
            dest.locked = src.locked;
            dest.portal_navigate = src.portal_navigate;
            dest.open_folders_inside = src.open_folders_inside;
            dest.hide_title_icon = src.hide_title_icon;
            dest.hide_when_empty = src.hide_when_empty;
            dest.raise_on_hover = src.raise_on_hover;
            dest.exclude_from_quick_hide = src.exclude_from_quick_hide;
            if src.smart.is_some() && dest.smart.is_some() {
                dest.smart.clone_from(&src.smart);
            }
        }
    }
}

#[test]
fn workspace_switches_legacy_defaults() {
    let v: Workbench = serde_json::from_str(r#"{"recent":false}"#).unwrap();
    assert!(!v.recent && v.incremental && !v.sync_displays);
    assert_eq!(serde_json::to_value(v).unwrap()["headerActivity"], true);
}
