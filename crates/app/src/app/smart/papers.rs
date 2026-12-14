//! Identify likely scholarly records on the smart-search worker. Keep one real
//! file per library/stem. Never follow links or hydrate cloud files for metadata.
use super::DesktopEntry;
use std::{collections::HashSet, io::Read, path::Path};

fn bibliography(text: &str) -> bool {
    let mut lines = text.trim_start_matches('\u{feff}').lines();
    if lines.next().map(str::trim) != Some("---") {
        return false;
    }
    let mut keys = HashSet::new();
    for line in lines.take_while(|l| l.trim() != "---") {
        if let Some((key, val)) = line.split_once(':') {
            let val = val.trim_matches([' ', '"', '\'']);
            if !matches!(val, "" | "null" | "[]" | "~") || key == "authors" {
                keys.insert(key.trim().to_ascii_lowercase());
            }
        }
    }
    keys.contains("title")
        && (keys.contains("doi")
            || keys.contains("arxiv")
            || (keys.contains("authors") || keys.contains("author"))
                && (keys.contains("journal") || keys.contains("year") || keys.contains("source")))
}

fn metadata(path: &Path, attrs: u32) -> bool {
    // Reparse, offline, recall-on-open or recall-on-data-access.
    if attrs & (0x400 | 0x1000 | 0x40000 | 0x400000) != 0 {
        return false;
    }
    let Ok(mut f) = std::fs::File::open(path) else {
        return false;
    };
    let mut buf = [0u8; 4096];
    let Ok(n) = f.read(&mut buf) else {
        return false;
    };
    bibliography(&String::from_utf8_lossy(&buf[..n]))
}

fn key(path: &Path, attrs: u32) -> Option<(String, bool)> {
    let ext = path.extension()?.to_str()?.to_ascii_lowercase();
    let pdf = ext == "pdf";
    if !pdf && ext != "md" {
        return None;
    }
    let stem = path.file_stem()?.to_str()?.to_lowercase();
    let dir = path.parent()?;
    let mut library = None;
    let mut zotero = false;
    let mut fulltext = false;
    let mut inbox = false;
    for ancestor in dir.ancestors() {
        let Some(name) = ancestor.file_name() else {
            continue;
        };
        let part = name.to_string_lossy().to_lowercase();
        if part.starts_with('.')
            || matches!(
                part.as_str(),
                "归档"
                    | "重复副本"
                    | "附件"
                    | "node_modules"
                    | "templates"
                    | "复现包解包"
                    | "台账备份"
                    | "下载清单"
                    | "备份"
                    | "重复文件"
            )
        {
            return None;
        }
        let bare = part.trim_start_matches(|c: char| c.is_ascii_digit() || " _-.".contains(c));
        if library.is_none()
            && matches!(
                bare,
                "文献"
                    | "文献库"
                    | "文献原文"
                    | "参考文献"
                    | "英文文献"
                    | "中文文献"
                    | "引用文献"
                    | "扩展文献"
                    | "papers"
                    | "literature"
                    | "pdf_oa"
            )
        {
            library = Some(ancestor);
        }
        zotero |= part == "zotero";
        fulltext |= part.starts_with("fulltext");
        inbox |= matches!(part.as_str(), "downloads" | "desktop" | "下载" | "桌面");
    }
    if [
        "readme",
        "文献索引",
        "文献台账",
        "待下载",
        "文献清单",
        "目录与链接",
        "校验报告",
        "下载报告",
        "审阅报告",
        "查重报告",
        "报告单",
        "讲座_课件",
        "赛题分析讲座",
        "论文检测报告",
        "文献检索报告",
        "会议通知",
        "课程表",
        "附录",
        "样板",
        "图解集",
        "模板",
        "申请表",
        "操作手册",
    ]
    .iter()
    .any(|s| stem.contains(s))
        || stem.starts_with('~')
        || stem.starts_with("00 ")
        || stem.starts_with("00_")
    {
        return None;
    }
    let number = stem
        .trim_start_matches(|c: char| c.is_ascii_alphabetic())
        .chars()
        .take_while(char::is_ascii_digit)
        .count()
        >= 2;
    let doi = stem.match_indices("10.").any(|(i, _)| {
        let tail = &stem[i + 3..];
        let n = tail.chars().take_while(char::is_ascii_digit).count();
        (4..=9).contains(&n) && tail[n..].starts_with(['_', '-', '.', '／'])
    });
    let named = doi
        || stem.contains("arxiv")
        || stem.contains("ssrn-")
        || stem.contains("10_1016")
        || (stem.contains("_")
            && ["学报", "研究", "经济", "管理", "金融"]
                .iter()
                .any(|s| stem.contains(s))
            && stem.chars().count() >= 15);
    let likely = if pdf {
        library.is_some() || zotero || fulltext && number || named
    } else {
        (library.is_some() && number)
            || ((library.is_some() || inbox || named || fulltext || number)
                && metadata(path, attrs))
    };
    likely.then(|| {
        (
            library
                .unwrap_or(dir)
                .join(stem)
                .to_string_lossy()
                .to_lowercase(),
            pdf,
        )
    })
}

pub(super) fn select(entries: &mut Vec<DesktopEntry>) {
    let mut seen = HashSet::new();
    // Prefer the PDF when both files were returned for the time window.
    entries.sort_by_key(|e| !e.file_name.to_ascii_lowercase().ends_with(".pdf"));
    entries.retain(|e| {
        !e.is_folder && key(&e.path, e.attributes).is_some_and(|(k, _)| seen.insert(k))
    });
    entries.sort_by_key(|e| std::cmp::Reverse(e.mtime));
}

#[test]
fn workspace_paper_pairs_and_noise() {
    let k = |p: &str| key(Path::new(p), 0).map(|(s, _)| s);
    let paper = k(r"D:\A\文献\PDF\01 数据.pdf");
    assert!(paper.is_some());
    assert_eq!(paper, k(r"D:\A\文献\01 数据.md"));
    assert_ne!(paper, k(r"D:\B\文献\01 数据.md"));
    assert_eq!(
        k(r"D:\02 文献\286 Li.pdf"),
        k(r"D:\02 文献\Markdown\已校验\286 Li.md")
    );
    assert!(k(r"D:\文献\README.md").is_none());
    assert!(k(r"D:\大学\查重报告\报告单_企业经济研究_张三.pdf").is_none());
    assert!(k(r"D:\参考文献\金融组赛题分析讲座_课件.pdf").is_none());
    assert!(k(r"D:\文献\附件\01 原文.pdf").is_none());
    assert!(k(r"D:\Desktop\WHICEB2027会议通知.pdf").is_none());
    assert!(k(r"D:\tools\docs\instructions.md").is_none());
    assert!(k(r"D:\fulltext_cnki\P0012_论文.pdf").is_some());
    assert!(bibliography(
        "---\ntitle: Paper\nauthors: [A]\nyear: 2024\n---\n"
    ));
    assert!(!bibliography("---\ntitle: Log\ndoi: null\n---\n"));
}
