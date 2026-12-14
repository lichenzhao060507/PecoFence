//! Only keep local paths for a completed disk inventory. Never cache file
//! bodies. Every reuse checks the current metadata and drops stale entries.
use super::{DesktopEntry, EntryOrigin, SmartSpec, entry_matches, inventory, shell};
use std::{
    fs,
    path::{Component, Path, PathBuf},
    time::Duration,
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
    if !meta.is_file()
        || meta.len() > 16 * 1024 * 1024
        || meta.modified().ok()?.elapsed().ok()? >= Duration::from_secs(6 * 3600)
    {
        return None;
    }
    let (filter, paths): (SmartSpec, Vec<PathBuf>) =
        serde_json::from_slice(&fs::read(file).ok()?).ok()?;
    if filter != *spec || paths.is_empty() {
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
    (!results.is_empty()).then_some(results)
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
    let paths: Vec<_> = entries.iter().map(|e| &e.path).collect();
    if let Ok(bytes) = serde_json::to_vec(&(spec, paths)) {
        let temp = file.with_extension("json.part");
        if fs::write(&temp, bytes).is_ok() {
            let _ = fs::rename(temp, file);
        }
    }
    (entries, n)
}

#[test]
fn workspace_cache_local_paths() {
    assert!(local(Path::new(r"D:\研究\数据.bin"), &['D']));
    assert!(!local(Path::new(r"D:relative"), &['D']));
    assert!(!local(Path::new(r"\\server\folder\big"), &['D']));
    assert!(!local(Path::new(r"Z:\folder\big"), &['D']));
}
