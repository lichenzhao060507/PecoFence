"""Read-only task snapshots for the shared DeskPlan process. Edits always use store.py."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import cache, lru_cache, wraps
import re
from threading import Lock
from time import monotonic
import yaml
import store

_active = ContextVar('deskplan_view', default=None)


class View:
    """One revision's read cache, shared by renderers and retired as a unit."""
    def __init__(self, epoch, revision, cycle):
        self.epoch, self.revision, self.cycle = epoch, revision, cycle
        self.values = {}
        self.pending = {}

    @contextmanager
    def use(self):
        token = _active.set(self)
        try:
            yield
        finally:
            _active.reset(token)


def per_view(read):
    # The standalone helpers still work outside the stream host. Within a
    # render, late reads can populate only the view that started them.
    standalone = cache(read)
    @wraps(read)
    def cached(*args):
        view = _active.get()
        if view is None:
            return standalone(*args)
        key = read, args
        if key in view.values:
            return view.values[key]
        # Only readers of this exact key in this view wait for each other.
        # Keep failures retryable, including a note temporarily being replaced.
        with view.pending.setdefault(key, Lock()):
            if key not in view.values:
                view.values[key] = read(*args)
            view.pending.pop(key, None)
            return view.values[key]
    cached.cache_clear = standalone.cache_clear
    return cached


@per_view
def note(path):
    st = path.stat()
    view = _active.get()
    return _read(path, st.st_mtime_ns, st.st_ctime_ns, st.st_size, view.cycle if view else None)


@per_view
def _resolved_root(root):
    return root.resolve(strict=True)


@lru_cache(maxsize=2048)
def _read(path, modified, created, size, cycle):
    # Resolve the vault once per render revision. Each file still needs its
    # own strict path and symlink check before reading any bytes.
    root = _resolved_root(store.ROOT) if _active.get() else store.ROOT.resolve(strict=True)
    raw = store.checked_note_path(path, root, existing=True).read_bytes()
    text = raw.decode('utf-8-sig')
    head = re.match(r'\A---[ \t]*\r?\n(.*?)(?=^---[ \t]*\r?$)', text, re.M|re.S)
    if not head:
        if text.startswith('---'):
            raise ValueError('missing front matter end')
        return {}, store.ident(raw)
    meta = yaml.load(head[1], Loader=getattr(yaml, 'CSafeLoader', yaml.SafeLoader)) or {}
    if not isinstance(meta, dict):
        raise ValueError('front matter must be a mapping')
    # These values become sort keys and labels in several views. Normalize
    # once, on the read side only. The digest still covers the original bytes.
    if 'title' in meta and (not isinstance(meta['title'], str) or not meta['title'].strip()):
        meta['title'] = path.stem
    if 'priority' in meta and meta['priority'] not in ('max', 'high', 'normal', 'low'):
        meta['priority'] = 'normal'
    if '状态' in meta and not isinstance(meta['状态'], str):
        meta['状态'] = ''
    return meta, store.ident(raw)


@per_view
def daily(path):
    if not path.is_file():
        return '', None
    raw = store.safe(path).read_bytes()
    return raw.decode('utf-8-sig'), store.ident(raw)


@per_view
def agenda_paths(root):
    return tuple(p for folder in ('TaskNotes/Tasks','TaskNotes/循环任务')
                 for p in (root/folder).rglob('*.md'))


class Watch:
    def __init__(self, root):
        self.handles = []
        self.version = None
        self.expires = 0
        self.cycle = None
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
        version = day, store.revision_hint()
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
                self.cycle = object()
                _read.cache_clear()
            self.version = version
            self.expires = monotonic() + (180 if self.handles else 25)
        return dirty
