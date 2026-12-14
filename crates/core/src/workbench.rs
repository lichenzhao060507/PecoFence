//! Preferences shared by the fork. Personal file paths never enter this settings block.
use crate::Layout;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[cfg_attr(feature = "schema", derive(schemars::JsonSchema))]
#[serde(default, rename_all = "camelCase")]
pub struct Workbench {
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
}
impl Default for Workbench {
    fn default() -> Self {
        Self {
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
        }
    }
}

impl Workbench {
    pub fn enabled(&self, template: Option<&str>) -> bool {
        match template {
            Some("papers") => self.papers,
            Some("agedDownloads") => self.aged_downloads,
            Some("allDrives") => self.large_files,
            Some("favorites") => self.favorites,
            Some("tagged") => self.tags,
            Some("recentFiles") => self.recent,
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
