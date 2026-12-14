//! Local collections. Store paths outside config exports and settings WebViews.
use super::*;
use std::fs;
mod presentation;
mod studies;
mod tracking;
pub(super) use studies::SCENES;
pub(super) const GROUP: u32 = studies::GROUP;
use presentation::paper_key;
pub(super) const PIN: u32 = 126;
pub(super) const NOTE: u32 = 127;
pub(super) const FOLD: u32 = 128;
type Identity = tracking::Identity;
type FollowResult = Vec<(String, String, Identity)>;
#[derive(Default, serde::Serialize, serde::Deserialize)]
#[serde(default)]
struct Extras {
    reading: Vec<String>,
    read_papers: HashSet<String>,
    deadlines: HashMap<String, String>,
    pins: HashSet<String>,
    notes: HashMap<String, String>,
    identities: HashMap<String, Identity>,
}
#[derive(serde::Serialize, serde::Deserialize)]
struct Saved {
    lists: Lists,
    extra: Extras,
}

pub(super) const FAVORITE: u32 = 120;
pub(super) const CLEAR: u32 = 121;
pub(super) const DONE: u32 = 124;
pub(super) const FORGET: u32 = 125;
type Lists = (Vec<String>, Vec<String>, HashMap<String, u8>);
pub(super) struct Library {
    file: PathBuf,
    data: Lists,
    readable: bool,
    extra: Extras,
    pending: Option<std::sync::mpsc::Receiver<FollowResult>>,
    collapsed: HashSet<PathBuf>,
    launching: HashSet<PathBuf>,
    unfolded: HashSet<(String, u64)>,
    editing: Option<(String, String)>,
}
fn key(path: &str) -> String {
    path.replace('/', "\\").to_lowercase()
}
fn present(list: &[String], path: &str) -> bool {
    let k = key(path);
    list.iter().any(|v| key(v) == k)
}
fn remove(list: &mut Vec<String>, path: &str) {
    let k = key(path);
    list.retain(|v| key(v) != k);
}
fn remember(list: &mut Vec<String>, path: String) {
    remove(list, &path);
    list.insert(0, path);
    list.truncate(60);
}
impl Library {
    pub(super) fn load(file: PathBuf) -> Self {
        let data = match fs::read(&file) {
            Ok(bytes) => serde_json::from_slice::<Saved>(&bytes).ok().or_else(|| {
                serde_json::from_slice::<Lists>(&bytes)
                    .ok()
                    .map(|lists| Saved {
                        lists,
                        extra: Extras::default(),
                    })
            }),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Some(Saved {
                lists: Lists::default(),
                extra: Extras::default(),
            }),
            Err(_) => None,
        };
        let readable = data.is_some();
        let Saved { lists, mut extra } = data.unwrap_or_else(|| Saved {
            lists: Lists::default(),
            extra: Extras::default(),
        });
        extra
            .read_papers
            .extend(extra.reading.iter().map(|p| studies::paper_id(p)));
        Self {
            file,
            readable,
            extra,
            pending: None,
            editing: None,
            collapsed: HashSet::new(),
            launching: HashSet::new(),
            unfolded: HashSet::new(),
            data: lists,
        }
    }
    fn save(&self) -> std::io::Result<()> {
        if !self.readable {
            return Err(std::io::ErrorKind::InvalidData.into());
        }
        let temp = self.file.with_extension("json.part");
        fs::write(
            &temp,
            serde_json::to_vec(&serde_json::json!({"lists":self.data,"extra":self.extra}))?,
        )?;
        fs::rename(temp, &self.file)
    }
    pub(super) fn tag(&self, path: &str) -> u8 {
        if self.data.2.is_empty() {
            return 0;
        }
        self.data.2.get(&key(path)).copied().unwrap_or(0)
    }
    pub(super) fn paths(
        &self,
        template: &str,
        settings: &pecofence_core::workbench::Workbench,
    ) -> Option<Vec<String>> {
        match template {
            "tagged" => Some(if settings.tags {
                self.data.2.keys().cloned().collect()
            } else {
                vec![]
            }),
            "favorites" => Some(if settings.favorites {
                self.data.0.clone()
            } else {
                vec![]
            }),
            "recentPapers" => Some(self.extra.reading.clone()),
            "recentFiles" => Some(if settings.recent {
                self.data.1.clone()
            } else {
                vec![]
            }),
            _ => None,
        }
    }
}
impl App {
    pub(super) fn collection_remove(&self, fence: FenceId) -> Option<u32> {
        let active = self.state.active_tab_of(self.state.host_of(fence));
        match self.state.smart_spec(active)?.template.as_deref() {
            Some("favorites") => Some(FAVORITE),
            Some("recentFiles" | "recentPapers") => Some(FORGET),
            Some("tagged") => Some(CLEAR),
            _ => None,
        }
    }
    pub(super) fn library_paths(&self, items: &[ItemId]) -> Vec<String> {
        items
            .iter()
            .filter_map(|id| self.state.item(*id)?.path())
            .filter(|p| Path::new(p).is_absolute())
            .map(str::to_owned)
            .collect()
    }
    pub(super) fn library_menu(&self, menu: &PopupMenu, fence: FenceId, items: &[ItemId]) {
        let paths = self.library_paths(items);
        if paths.is_empty() {
            return;
        }
        let opts = &self.state.config.settings.workbench;
        let all_pinned = paths.iter().all(|p| self.workbench.pinned(p));
        menu.item(
            PIN,
            if all_pinned {
                "取消置顶"
            } else {
                "置顶显示"
            },
            false,
            false,
        );
        if let [only] = items {
            self.study_actions(menu, fence, &paths[0]);
            menu.item(NOTE, "文件备注与到期提醒…", false, false);
            if self.is_paper_view(fence)
                && let Some(item) = self.state.item(*only)
            {
                let k = paper_key(item);
                let opened = self.workbench.unfolded.contains(&k);
                if self
                    .state
                    .fence(self.state.active_tab_of(self.state.host_of(fence)))
                    .is_some_and(|f| {
                        self.state
                            .unsorted_items_of(f)
                            .filter(|other| paper_key(other) == k)
                            .take(2)
                            .count()
                            > 1
                    })
                {
                    menu.item(
                        FOLD,
                        if opened {
                            "收起同名文献"
                        } else {
                            "展开同名文献 · 查看各路径"
                        },
                        false,
                        false,
                    );
                }
            }
        }
        if opts.favorites {
            let all = paths.iter().all(|p| present(&self.workbench.data.0, p));
            menu.item(
                FAVORITE,
                if all {
                    "移出收藏夹"
                } else {
                    "加入收藏夹"
                },
                false,
                false,
            );
        }
        if opts.tags {
            let tags = PopupMenu::new();
            for (i, name) in [
                "清除标签",
                opts.tag_names[0].as_str(),
                opts.tag_names[1].as_str(),
                opts.tag_names[2].as_str(),
            ]
            .iter()
            .enumerate()
            {
                tags.item(
                    CLEAR + i as u32,
                    name,
                    paths.iter().all(|p| self.workbench.tag(p) == i as u8),
                    false,
                );
            }
            menu.submenu("颜色标签", tags);
        }
        if opts.recent
            && paths.iter().any(|p| {
                present(&self.workbench.data.1, p) || present(&self.workbench.extra.reading, p)
            })
        {
            menu.item(FORGET, "从最近使用移除", false, false);
        }
    }
    pub(super) fn library_action(&mut self, cmd: u32, items: &[ItemId]) {
        let paths = self.library_paths(items);
        if cmd >= studies::SOURCE {
            if let [path] = paths.as_slice() {
                self.study_action(cmd, path);
            }
            return;
        }
        if cmd == FOLD {
            if let Some(it) = items.first().and_then(|id| self.state.item(*id)) {
                let k = paper_key(it);
                if !self.workbench.unfolded.remove(&k) {
                    self.workbench.unfolded.insert(k);
                }
                self.refresh_all();
                for host in self.fences.keys().copied().collect::<Vec<_>>() {
                    self.apply_portal_deco(host);
                }
            }
            return;
        }
        if cmd == NOTE {
            if let [p] = paths.as_slice() {
                self.workbench.editing = Some((uuid::Uuid::new_v4().to_string(), p.clone()));
                self.open_settings_page("workbench", Some("fileMemo"));
                self.push_settings_state();
            }
            return;
        }
        let unpin = paths.iter().all(|p| self.workbench.pinned(p));
        let all = paths.iter().all(|p| present(&self.workbench.data.0, p));
        let (favorites, recent, tags) = &mut self.workbench.data;
        for path in paths {
            match cmd {
                PIN if unpin => {
                    self.workbench.extra.pins.remove(&key(&path));
                }
                PIN => {
                    self.workbench.extra.pins.insert(key(&path));
                }
                FAVORITE if all => remove(favorites, &path),
                FAVORITE if !present(favorites, &path) => favorites.push(path),
                FORGET => {
                    remove(recent, &path);
                    remove(&mut self.workbench.extra.reading, &path);
                }
                CLEAR => {
                    tags.remove(&key(&path));
                }
                n if n > CLEAR && n <= DONE => {
                    tags.insert(key(&path), (cmd - CLEAR) as u8);
                }
                _ => {}
            }
        }
        self.save_library();
        self.refresh_library();
    }
    fn save_library(&mut self) {
        if let Err(error) = self.workbench.save() {
            tracing::warn!(%error,"local library could not be saved");
            self.workbench = Library::load(self.workbench.file.clone());
            self.settings_error("工作台记录未能保存，请检查本地配置目录");
        }
    }
    pub(super) fn clear_recent(&mut self) {
        self.workbench.data.1.clear();
        self.workbench.extra.reading.clear();
        self.workbench.extra.read_papers.clear();
        self.save_library();
        self.refresh_library();
    }
    pub(super) fn remember_open(&mut self, item: ItemId) {
        if !self.state.config.settings.workbench.recent {
            return;
        }
        let Some(it) = self.state.item(item) else {
            return;
        };
        if it.is_folder {
            return;
        }
        let Some(path) = it.path().map(str::to_owned) else {
            return;
        };
        let paper = self
            .state
            .fences()
            .iter()
            .filter(|f| {
                matches!(
                    f.smart.as_ref().and_then(|s| s.template.as_deref()),
                    Some("papers" | "recentPapers")
                )
            })
            .any(|f| {
                self.state
                    .unsorted_items_of(f)
                    .any(|it| it.path().is_some_and(|p| p.eq_ignore_ascii_case(&path)))
            });
        if paper {
            self.record_paper(&path);
        }
        let path = path.as_str();
        if !Path::new(path).is_absolute()
            || self.workbench.data.1.first().is_some_and(|p| p == path)
        {
            return;
        }
        remember(&mut self.workbench.data.1, path.to_owned());
        self.track_library();
        self.save_library();
        self.refresh_collections(true);
    }
    fn refresh_collections(&mut self, recent_only: bool) {
        let ids: Vec<_> = self
            .state
            .fences()
            .iter()
            .filter(
                |f| match f.smart.as_ref().and_then(|s| s.template.as_deref()) {
                    Some("recentFiles" | "recentPapers") => true,
                    Some("favorites" | "tagged") => !recent_only,
                    _ => false,
                },
            )
            .map(|f| f.id)
            .collect();
        for id in ids {
            self.run_smart(id, "collection changed");
        }
    }
    pub(super) fn refresh_library(&mut self) {
        self.track_library();
        self.refresh_collections(false);
        self.refresh_all();
    }
}
#[test]
fn workspace_recent_paths() {
    let mut list = vec![];
    for i in 0..70 {
        remember(&mut list, format!("C:/{i}"))
    }
    remember(&mut list, r"c:\32".into());
    assert_eq!(list.len(), 60);
    assert_eq!(list[0], r"c:\32");
    remove(&mut list, "C:/32");
    assert_eq!(list.len(), 59);
    assert_eq!(list[0], "C:/69");
}

#[test]
fn workspace_local_library_round_trip() {
    let path = std::env::temp_dir().join(format!("peco-library-{}.json", uuid::Uuid::new_v4()));
    let mut l = Library::load(path.clone());
    let file = "C:/Data/论文.pdf";
    l.data.0.push(file.into());
    l.data.2.insert(key(file), 2);
    l.save().unwrap();
    let restored = Library::load(path.clone());
    assert!(present(&restored.data.0, "c:/data/论文.pdf"));
    assert_eq!(restored.tag("C:/DATA/论文.pdf"), 2);
    fs::write(&path, b"bad json").unwrap();
    assert!(Library::load(path.clone()).save().is_err());
    assert_eq!(fs::read(&path).unwrap(), b"bad json");
    fs::remove_file(path).unwrap();
}

impl Library {
    fn paths_to_track(&self) -> HashMap<String, String> {
        self.data
            .2
            .keys()
            .chain(&self.extra.pins)
            .chain(&self.extra.reading)
            .chain(self.extra.deadlines.keys())
            .chain(self.extra.notes.keys())
            .chain(&self.data.1)
            .chain(&self.data.0)
            .map(|p| (key(p), p.clone()))
            .collect()
    }
    fn relocate(&mut self, old: &str, new: &str) -> bool {
        let k = key(old);
        let to = key(new);
        if k == to {
            return false;
        }
        let mut moved = false;
        for list in [&mut self.data.0, &mut self.data.1, &mut self.extra.reading] {
            if present(list, old) {
                remove(list, new);
                for path in list.iter_mut() {
                    if key(path) == k {
                        *path = new.to_owned();
                    }
                }
                moved = true;
            }
        }
        if self.extra.read_papers.remove(&studies::paper_id(old)) {
            self.extra.read_papers.insert(studies::paper_id(new));
            moved = true;
        }
        if let Some(date) = self.extra.deadlines.remove(&k) {
            self.extra.deadlines.entry(to.clone()).or_insert(date);
            moved = true;
        }
        if let Some(tag) = self.data.2.remove(&k) {
            self.data.2.entry(to.clone()).or_insert(tag);
            moved = true;
        }
        if self.extra.pins.remove(&k) {
            self.extra.pins.insert(to.clone());
            moved = true;
        }
        if let Some(note) = self.extra.notes.remove(&k) {
            self.extra
                .notes
                .entry(to.clone())
                .and_modify(|n| {
                    if *n != note {
                        n.push_str(" · ");
                        n.push_str(&note)
                    }
                })
                .or_insert(note);
            moved = true;
        }
        if let Some((_, p)) = &mut self.editing
            && key(p) == k
        {
            *p = new.into();
        }
        if let Some(identity) = self.extra.identities.remove(&k) {
            self.extra.identities.insert(to, identity);
        }
        moved
    }
}
impl App {
    pub(super) fn library_rename(&mut self, old: &Path, new: &Path) {
        if self
            .workbench
            .relocate(&old.to_string_lossy(), &new.to_string_lossy())
        {
            self.save_library();
            self.refresh_collections(false);
        }
    }
    pub(super) fn track_library(&mut self) {
        if self.workbench.pending.is_some() {
            return;
        }
        let paths = self.workbench.paths_to_track();
        let ids = &mut self.workbench.extra.identities;
        let len = ids.len();
        ids.retain(|k, _| paths.contains_key(k));
        let previous = ids.clone();
        if len != previous.len() {
            self.save_library();
        }
        if paths.is_empty() {
            return;
        }
        let (tx, rx) = std::sync::mpsc::channel();
        let control = self.control.hwnd().0 as isize;
        let ok = std::thread::Builder::new()
            .name("peco-file-identity".into())
            .spawn(move || {
                let found = paths
                    .into_iter()
                    .filter_map(|(k, path)| {
                        let (new, id) = tracking::follow(&path, previous.get(&k).copied())?;
                        Some((path, new, id))
                    })
                    .collect();
                let _ = tx.send(found);
                window::post_message(
                    HWND(control as *mut core::ffi::c_void),
                    crate::commands::WM_APP_SMART_READ,
                    0,
                    0,
                );
            });
        if ok.is_ok() {
            self.workbench.pending = Some(rx)
        }
    }
    pub(super) fn finish_tracking(&mut self) {
        let Some(rx) = self.workbench.pending.take() else {
            return;
        };
        let results = match rx.try_recv() {
            Ok(items) => items,
            Err(std::sync::mpsc::TryRecvError::Empty) => {
                self.workbench.pending = Some(rx);
                return;
            }
            Err(_) => return,
        };
        let active = self.workbench.paths_to_track();
        let mut moved = false;
        let mut dirty = false;
        for (from, to, id) in results {
            if !active.contains_key(&key(&from)) {
                continue;
            }
            moved |= self.workbench.relocate(&from, &to);
            dirty |= self.workbench.extra.identities.insert(key(&to), id) != Some(id);
        }
        if moved || dirty {
            self.save_library();
        }
        if moved {
            self.refresh_library();
        }
    }
    pub(super) fn memo_state(&self) -> Option<serde_json::Value> {
        let (token, p) = self.workbench.editing.as_ref()?;
        Some(
            serde_json::json!({"token":token,"label":Path::new(p).file_name()?.to_string_lossy(),"due":self.workbench.extra.deadlines.get(&key(p)),"text":self.workbench.extra.notes.get(&key(p))}),
        )
    }
    pub(super) fn finish_memo(&mut self, v: &serde_json::Value) {
        let Some((token, path)) = &self.workbench.editing else {
            return;
        };
        if Some(token.as_str()) != v["token"].as_str() {
            return;
        }
        let k = key(path);
        self.workbench.editing = None;
        if let Some(text) = v["text"].as_str() {
            if let Some(due) = v["due"].as_str() {
                if due.is_empty() {
                    self.workbench.extra.deadlines.remove(&k);
                } else if due.len() == 10
                    && due.bytes().enumerate().all(|(i, b)| {
                        if matches!(i, 4 | 7) {
                            b == b'-'
                        } else {
                            b.is_ascii_digit()
                        }
                    })
                {
                    self.workbench.extra.deadlines.insert(k.clone(), due.into());
                }
            }
            let text: String = text
                .trim()
                .chars()
                .filter(|c| !c.is_control())
                .take(160)
                .collect();
            if text.is_empty() {
                self.workbench.extra.notes.remove(&k);
            } else {
                self.workbench.extra.notes.insert(k, text);
            }
            self.save_library();
            self.refresh_library();
        }
        self.push_settings_state();
    }
}
#[test]
fn workspace_metadata_follows() {
    let mut lib = Library::load(std::env::temp_dir().join(uuid::Uuid::new_v4().to_string()));
    lib.data.0.push("D:/old".into());
    lib.extra.pins.insert(key("D:/old"));
    lib.data.2.insert(key("D:/old"), 1);
    lib.extra.notes.insert(key("D:/old"), "待校对".into());
    lib.extra
        .deadlines
        .insert(key("D:/old"), "2026-12-01".into());
    lib.extra.reading.push("D:/old".into());
    assert!(lib.relocate("d:/OLD", "D:/new"));
    assert_eq!(lib.extra.deadlines[&key("D:/new")], "2026-12-01");
    assert!(present(&lib.extra.reading, "D:/new"));
    assert!(lib.pinned("d:/new") && present(&lib.data.0, "D:/new"));
    assert_eq!(lib.tag("D:/new"), 1);
    assert_eq!(lib.extra.notes[&key("D:/new")], "待校对");
}
