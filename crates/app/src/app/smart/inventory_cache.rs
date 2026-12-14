//! Only keep local paths for a completed disk inventory. Never cache file
//! bodies. Every reuse checks the current metadata and drops stale entries.
use super::{DesktopEntry, EntryOrigin, SmartSpec, entry_matches, inventory, shell};
use std::{
    collections::HashSet,
    fs,
    path::{Component, Path, PathBuf},
};

fn local(path: &Path, drives: &[char]) -> bool {
    let mut parts = path.components();
    let Some(Component::Prefix(p)) = parts.next() else {
        return false;
    };
    let std::path::Prefix::Disk(letter) = p.kind() else {
        return false;
    };
    drives.contains(&(letter as char))
        && matches!(parts.next(), Some(Component::RootDir))
        && parts.all(|c| matches!(c, Component::Normal(_)))
}

fn read(file: &Path, spec: &SmartSpec) -> Option<Vec<DesktopEntry>> {
    let meta = fs::symlink_metadata(file).ok()?;
    if !meta.is_file() || meta.len() > 16 * 1024 * 1024 {
        return None;
    }
    let (filter, paths): (SmartSpec, Vec<PathBuf>) =
        serde_json::from_slice(&fs::read(file).ok()?).ok()?;
    if filter != *spec {
        return None;
    }
    let drives: Vec<_> = pecofence_platform::sysinfo::local_drives()
        .iter()
        .map(|d| d.letter)
        .collect();
    let now = pecofence_core::now_unix();
    let results: Vec<_> = paths
        .into_iter()
        .filter(|p| local(p, &drives))
        .filter_map(|p| shell::stat_search_entry(&p, EntryOrigin::UserDesktop, true))
        .filter(|e| !e.is_folder && entry_matches(spec, e, false, now))
        .collect();
    Some(results)
}

pub(super) fn read_or_scan(
    file: &Path,
    spec: &SmartSpec,
    refresh: bool,
) -> (Vec<DesktopEntry>, usize) {
    if !refresh && let Some(entries) = read(file, spec) {
        let n = entries.len();
        return (entries, n);
    }
    let (entries, n) = inventory(spec);
    save(file, spec, &entries);
    (entries, n)
}

pub(super) fn merge(
    file: &Path,
    spec: &SmartSpec,
    candidates: impl Iterator<Item = PathBuf>,
) -> Vec<DesktopEntry> {
    let mut entries = read(file, spec).unwrap_or_default();
    let drives: Vec<_> = pecofence_platform::sysinfo::local_drives()
        .iter()
        .map(|d| d.letter)
        .collect();
    let mut known: HashSet<_> = entries
        .iter()
        .map(|e| e.path.to_string_lossy().to_lowercase())
        .collect();
    let now = pecofence_core::now_unix();
    for path in candidates {
        if !local(&path, &drives) {
            continue;
        }
        let key = path.to_string_lossy().to_lowercase();
        if key.contains(r"\$recycle.bin\") || !known.insert(key) {
            continue;
        }
        if let Some(e) = shell::stat_search_entry(&path, EntryOrigin::UserDesktop, true)
            && !e.is_folder
            && entry_matches(spec, &e, false, now)
        {
            entries.push(e)
        }
    }
    entries.sort_by_key(|e| std::cmp::Reverse(e.size));
    save(file, spec, &entries);
    entries
}

fn save(file: &Path, spec: &SmartSpec, entries: &[DesktopEntry]) {
    let paths: Vec<_> = entries.iter().map(|e| &e.path).collect();
    if let Ok(bytes) = serde_json::to_vec(&(spec, paths)) {
        if fs::read(file).is_ok_and(|old| old == bytes) {
            return;
        }
        let temp = file.with_extension("json.part");
        if fs::write(&temp, bytes).is_ok() {
            let _ = fs::rename(temp, file);
        }
    }
}

#[test]
fn workspace_cache_local_paths() {
    assert!(local(Path::new(r"D:\研究\数据.bin"), &['D']));
    assert!(!local(Path::new(r"D:relative"), &['D']));
    assert!(!local(Path::new(r"\\server\folder\big"), &['D']));
    assert!(!local(Path::new(r"Z:\folder\big"), &['D']));
}

#[test]
fn workspace_incremental_disk_cache() {
    let dir = std::env::temp_dir().join(format!("peco-increment-{}", uuid::Uuid::new_v4()));
    fs::create_dir(&dir).unwrap();
    let file = dir.join("cache.json");
    let item = dir.join("example.pdf");
    let spec = SmartSpec {
        template: Some("allDrives".into()),
        all_of: vec![pecofence_core::Cond::FilesOnly],
        ..Default::default()
    };
    save(&file, &spec, &[]);
    assert_eq!(read_or_scan(&file, &spec, false).1, 0);
    fs::write(&item, b"sample").unwrap();
    let hits = merge(&file, &spec, [item.clone(), item.clone()].into_iter());
    assert_eq!(hits.len(), 1);
    assert_eq!(merge(&file, &spec, std::iter::empty()).len(), 1);
    fs::remove_file(&item).unwrap();
    assert!(merge(&file, &spec, std::iter::empty()).is_empty());
    assert!(read(&file, &spec).unwrap().is_empty());
    fs::remove_file(file).unwrap();
    fs::remove_dir(dir).unwrap();
}
