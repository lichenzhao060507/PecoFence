//! Local collections. Store paths outside config exports and settings WebViews.
use super::*;
use std::fs;

pub(super) const FAVORITE: u32 = 120;
pub(super) const CLEAR: u32 = 121;
pub(super) const DONE: u32 = 124;
pub(super) const FORGET: u32 = 125;
type Lists = (Vec<String>, Vec<String>, HashMap<String, u8>);
pub(super) struct Library {
    file: PathBuf,
    data: Lists,
    readable: bool,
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
            Ok(bytes) => serde_json::from_slice::<Lists>(&bytes).ok(),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Some(Lists::default()),
            Err(_) => None,
        };
        Self {
            file,
            readable: data.is_some(),
            data: data.unwrap_or_default(),
        }
    }
    fn save(&self) -> std::io::Result<()> {
        if !self.readable {
            return Err(std::io::ErrorKind::InvalidData.into());
        }
        let temp = self.file.with_extension("json.part");
        fs::write(&temp, serde_json::to_vec(&self.data)?)?;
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
            "favorites" => Some(if settings.favorites {
                self.data.0.clone()
            } else {
                vec![]
            }),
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
            Some("recentFiles") => Some(FORGET),
            _ => None,
        }
    }
    fn library_paths(&self, items: &[ItemId]) -> Vec<String> {
        items
            .iter()
            .filter_map(|id| self.state.item(*id)?.path())
            .filter(|p| Path::new(p).is_absolute())
            .map(str::to_owned)
            .collect()
    }
    pub(super) fn library_menu(&self, menu: &PopupMenu, items: &[ItemId]) {
        let paths = self.library_paths(items);
        if paths.is_empty() {
            return;
        }
        let opts = &self.state.config.settings.workbench;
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
                "杏黄 · 待处理",
                "雾蓝 · 进行中",
                "松绿 · 已完成",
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
        if opts.recent && paths.iter().any(|p| present(&self.workbench.data.1, p)) {
            menu.item(FORGET, "从最近使用移除", false, false);
        }
    }
    pub(super) fn library_action(&mut self, cmd: u32, items: &[ItemId]) {
        let paths = self.library_paths(items);
        let all = paths.iter().all(|p| present(&self.workbench.data.0, p));
        let (favorites, recent, tags) = &mut self.workbench.data;
        for path in paths {
            match cmd {
                FAVORITE if all => remove(favorites, &path),
                FAVORITE if !present(favorites, &path) => favorites.push(path),
                FORGET => remove(recent, &path),
                CLEAR => {
                    tags.remove(&key(&path));
                }
                CLEAR..=DONE => {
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
        let Some(path) = it.path() else { return };
        if !Path::new(path).is_absolute()
            || self.workbench.data.1.first().is_some_and(|p| p == path)
        {
            return;
        }
        remember(&mut self.workbench.data.1, path.to_owned());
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
                    Some("recentFiles") => true,
                    Some("favorites") => !recent_only,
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
