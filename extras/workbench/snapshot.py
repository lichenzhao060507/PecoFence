"""Read-only task snapshots for the shared DeskPlan process. Edits always use store.py."""
from functools import cache, lru_cache
import re
from time import monotonic
import yaml
import store

@cache
def note(path):
    st = path.stat()
    return _read(path, st.st_mtime_ns, st.st_ctime_ns, st.st_size)


@lru_cache(maxsize=2048)
def _read(path, modified, created, size):
    raw = store.safe(path).read_bytes()
    text = raw.decode('utf-8-sig')
    head = re.match(r'\A---[ \t]*\r?\n(.*?)(?=^---[ \t]*\r?$)', text, re.M|re.S)
    if not head:
        if text.startswith('---'):
            raise ValueError('missing front matter end')
        return {}, store.ident(raw)
    return yaml.load(head[1], Loader=getattr(yaml, 'CSafeLoader', yaml.SafeLoader)) or {}, store.ident(raw)


@cache
def daily(path):
    if not path.is_file():
        return '', None
    raw = store.safe(path).read_bytes()
    return raw.decode('utf-8-sig'), store.ident(raw)


@cache
def agenda_paths(root):
    return tuple(p for folder in ('TaskNotes/Tasks','TaskNotes/循环任务')
                 for p in (root/folder).rglob('*.md'))


class Watch:
    def __init__(self, root):
        self.handles = []
        self.version = None
        self.expires = 0
        try:
            import win32file, win32event
            self.api, self.wait = win32file, win32event.WaitForSingleObject
            for folder in ('TaskNotes', '规划', '日历', ''):
                self.handles.append(win32file.FindFirstChangeNotification(
                    str(root / folder), bool(folder), 0x1b))
        except Exception:
            self.close()

    def close(self):
        while self.handles:
            self.api.FindCloseChangeNotification(self.handles.pop())

    def changed(self, day):
        version = day, store.get('revision.json', 0)
        dirty = version != self.version or monotonic() >= self.expires
        try:
            for h in self.handles:
                if self.wait(h, 0) == 0:
                    dirty = True
                    self.api.FindNextChangeNotification(h)
        except Exception:
            self.close()
            dirty = True
        if dirty:
            if self.version is None or monotonic() >= self.expires:
                _read.cache_clear()
            self.version = version
            self.expires = monotonic() + (180 if self.handles else 25)
        return dirty
