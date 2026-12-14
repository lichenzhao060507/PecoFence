//! Resolve missing local paths by NTFS identity without scanning directories.
use std::{
    ffi::c_void,
    fs::{File, OpenOptions},
    os::windows::{
        fs::OpenOptionsExt,
        io::{AsRawHandle, FromRawHandle},
    },
    path::Path,
};
type Handle = *mut c_void;
#[repr(C)]
struct IdDescriptor {
    size: u32,
    kind: u32,
    id: u64,
    high: u64,
}
#[link(name = "kernel32")]
unsafe extern "system" {
    fn GetFileInformationByHandle(h: Handle, info: *mut u32) -> i32;
    fn GetFinalPathNameByHandleW(h: Handle, name: *mut u16, len: u32, flags: u32) -> u32;
    fn OpenFileById(
        h: Handle,
        desc: *const IdDescriptor,
        access: u32,
        share: u32,
        security: *mut c_void,
        flags: u32,
    ) -> Handle;
}
#[derive(Clone, Copy, Debug, serde::Serialize, serde::Deserialize, PartialEq, Eq)]
pub(super) struct Identity {
    volume: u32,
    id: u64,
    birth: u64,
}
fn open(path: &str) -> Option<File> {
    OpenOptions::new()
        .access_mode(0)
        .share_mode(7)
        .custom_flags(0x02000000)
        .open(path)
        .ok()
}
fn identity(file: &File) -> Option<Identity> {
    // BY_HANDLE_FILE_INFORMATION consists of thirteen consecutive DWORDs.
    let mut info = [0u32; 13];
    // SAFETY: a live file and a writable, DWORD-aligned output buffer.
    if unsafe { GetFileInformationByHandle(file.as_raw_handle(), info.as_mut_ptr()) } == 0 {
        return None;
    }
    let id = (u64::from(info[11]) << 32) | u64::from(info[12]);
    (id != 0).then_some(Identity {
        volume: info[7],
        id,
        birth: (u64::from(info[2]) << 32) | u64::from(info[1]),
    })
}
fn resolve(root: &str, expected: Identity) -> Option<String> {
    let hint = open(root)?;
    let desc = IdDescriptor {
        size: std::mem::size_of::<IdDescriptor>() as u32,
        kind: 0,
        id: expected.id,
        high: 0,
    };
    // SAFETY: valid volume hint and FILE_ID_DESCRIPTOR. Only request metadata.
    let h = unsafe {
        OpenFileById(
            hint.as_raw_handle(),
            &desc,
            0,
            7,
            std::ptr::null_mut(),
            0x02000000,
        )
    };
    if h.is_null() || h as isize == -1 {
        return None;
    }
    // SAFETY: OpenFileById returned an owned, valid file handle.
    let file = unsafe { File::from_raw_handle(h) };
    if identity(&file)? != expected {
        return None;
    }
    let mut buf = vec![0u16; 32768];
    // SAFETY: output capacity equals the supplied length in UTF-16 code units.
    let n = unsafe { GetFinalPathNameByHandleW(h, buf.as_mut_ptr(), buf.len() as u32, 0) } as usize;
    if n == 0 || n >= buf.len() {
        return None;
    }
    let text = String::from_utf16(&buf[..n]).ok()?;
    let path = text.strip_prefix(r"\\?\")?;
    if !path.get(..3)?.eq_ignore_ascii_case(root) || path.to_lowercase().contains(r"\$recycle.bin\")
    {
        return None;
    }
    Some(path.into())
}
pub(super) fn follow(path: &str, prior: Option<Identity>) -> Option<(String, Identity)> {
    if !Path::new(path).is_absolute()
        || !path.as_bytes()[0].is_ascii_alphabetic()
        || path.get(1..3) != Some(":\\")
    {
        return None;
    }
    if let Some(f) = open(path) {
        let current = identity(&f)?;
        if let Some(old) = prior
            && old != current
            && let Some(moved) = resolve(path.get(..3)?, old)
        {
            return Some((moved, old));
        }
        return Some((path.to_owned(), current));
    }
    let prior = prior?;
    Some((resolve(path.get(..3)?, prior)?, prior))
}
#[test]
fn workspace_file_identity_move() {
    let dir = std::env::temp_dir().join(format!("peco-follow-{}", uuid::Uuid::new_v4()));
    std::fs::create_dir_all(dir.join("sub")).unwrap();
    let src = dir.join("test.txt");
    let dst = dir.join("sub").join("new.txt");
    std::fs::write(&src, b"x").unwrap();
    let a = src.to_str().unwrap();
    let id = follow(a, None).unwrap().1;
    std::fs::rename(&src, &dst).unwrap();
    let result = follow(a, Some(id)).unwrap();
    let actual = std::fs::canonicalize(result.0).unwrap();
    let expected = std::fs::canonicalize(&dst).unwrap();
    std::fs::remove_file(&dst).unwrap();
    std::fs::remove_dir(dir.join("sub")).unwrap();
    std::fs::remove_dir(dir).unwrap();
    assert_eq!(actual, expected);
}
