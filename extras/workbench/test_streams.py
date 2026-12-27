"""Cross-panel concurrency tests using a stub host and a temporary vault."""
import datetime as dt
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import threading
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

if os.name != 'nt':
    raise unittest.SkipTest('DeskPlan uses Windows file locking')


def load_streams():
    # No dependency on a personal panel, editor, or an actual notes folder.
    host = types.ModuleType('panel')
    host.A = host.B = host.G = host.O = host.S = host.V = ''
    host.btn = host.cell = host.esc = host.line = str
    host.Panel = type('Panel', (), {'__init__': lambda self, k: setattr(self, 'kind', k)})
    host.tasks = host.plan = host.rows = lambda: None
    spec = importlib.util.spec_from_file_location('streams_test_target', Path(__file__).with_name('tabs.py'))
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, panel=host):
        spec.loader.exec_module(module)
    return module


with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
        'DESKPLAN_VAULT': tmp, 'LOCALAPPDATA': tmp}):
    import snapshot
    import store
    tabs = load_streams()


class Streams(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        root = base / 'vault'
        root.mkdir()
        for name in ('TaskNotes', '规划', '日历'):
            (root/name).mkdir()
        self.path = root/'TaskNotes'/'task.md'
        self.path.write_text('---\ntitle: old\n---\n', encoding='utf8')
        for module, key, val in ((store,'ROOT',root), (store,'DATA',base/'state'), (tabs,'ROOT',root)):
            original = getattr(module, key)
            setattr(module, key, val)
            self.addCleanup(setattr, module, key, original)
        self.src = tabs.Sources()
        self.addCleanup(self.src.close)
        self.addCleanup(snapshot._read.cache_clear)

    def page(self, kind, render):
        page = tabs.Pages(kind, self.src)
        page.last, page.page, page.tab, page.until = None, 0, 'next', 0
        page.actions = {}
        page.render = render
        return page

    def test_blocked_scan_does_not_lock_other_page_or_publish_stale_actions(self):
        entered, release = threading.Event(), threading.Event()
        seen = []
        def scan():
            name = snapshot.note(self.path)[0]['title']
            seen.append(name)
            today.actions = {'done': name}
            if len(seen)==1:
                entered.set()
                if not release.wait(8):
                    raise TimeoutError()
            return name
        today = self.page('today', scan)
        focus = self.page('focus', lambda: snapshot.note(self.path)[0]['title'])
        pending = []
        with ThreadPoolExecutor(2) as pool:
            slow = pool.submit(today.show, lambda: pending.append(True))
            try:
                self.assertTrue(entered.wait(5))
                self.path.write_text('---\ntitle: new task\n---\n', encoding='utf8')
                store.changed()
                self.assertEqual(pool.submit(focus.show).result(timeout=3), 'new task')
            finally:
                release.set()
            self.assertEqual(slow.result(timeout=5), 'new task')
        self.assertEqual((seen, pending), (['old','new task'], [True]))
        self.assertEqual(today.actions, {'done':'new task'})
        self.assertEqual(today.revision, focus.revision)

    def test_replaced_view_cannot_repopulate_new_cache(self):
        # An old read may finish after the new view, even if both have the same key.
        entered, release = threading.Event(), threading.Event()
        @snapshot.per_view
        def value():
            if threading.current_thread() is threading.main_thread():
                return 'new'
            entered.set()
            release.wait(5)
            return 'old'
        view = self.src.refresh()
        def old():
            with view.use():
                return value()
        with ThreadPoolExecutor(1) as pool:
            task = pool.submit(old)
            try:
                self.assertTrue(entered.wait(3))
                self.src.invalidate()
                current = self.src.refresh()
                with current.use():
                    self.assertEqual(value(), 'new')
            finally:
                release.set()
            self.assertEqual(task.result(timeout=5), 'old')
        with current.use():
            self.assertEqual(value(), 'new')

    def test_same_view_reads_once_and_distinct_key_does_not_wait(self):
        entered, release = threading.Event(), threading.Event()
        calls = []
        @snapshot.per_view
        def slow(key):
            calls.append(key)
            if key=='same':
                entered.set()
                if not release.wait(8):
                    raise TimeoutError()
            return object()
        view = self.src.refresh()
        def get(key):
            with view.use():
                return slow(key)
        with ThreadPoolExecutor(3) as pool:
            first = pool.submit(get,'same')
            try:
                self.assertTrue(entered.wait(3))
                second = pool.submit(get,'same')
                pool.submit(get,'other').result(timeout=3)
            finally:
                release.set()
            self.assertIs(first.result(timeout=3), second.result(timeout=3))
        self.assertEqual(calls, ['same','other'])
        self.assertFalse(view.pending)

    def test_per_file_checks_are_preserved_and_read_error_can_retry(self):
        other = store.ROOT.parent / 'outside.md'
        other.write_text('outside',encoding='utf8')
        view = self.src.refresh()
        with view.use():
            with self.assertRaises(ValueError):
                snapshot.note(other)
            with patch.object(Path, 'is_symlink', return_value=True), self.assertRaises(ValueError):
                snapshot.note(self.path)
            with patch.object(Path, 'read_bytes', side_effect=PermissionError('busy')), self.assertRaises(PermissionError):
                snapshot.note(self.path)
            self.assertEqual(snapshot.note(self.path)[0]['title'], 'old')
            self.assertEqual(store.safe(self.path),self.path)
            with self.assertRaises(ValueError):
                store.safe(other)

    def test_manual_refresh_reads_same_size_same_mtime_edit(self):
        with self.src.refresh().use():
            self.assertEqual(snapshot.note(self.path)[0]['title'],'old')
        before = self.path.stat()
        self.path.write_text('---\ntitle: new\n---\n',encoding='utf8')
        os.utime(self.path,ns=(before.st_atime_ns,before.st_mtime_ns))
        self.src.invalidate()
        with self.src.refresh().use():
            self.assertEqual(snapshot.note(self.path)[0]['title'],'new')

    def test_focus_frame_keeps_its_action_map_and_refresh_discards_it(self):
        calls = []
        def draw():
            calls.append(focus.tab)
            focus.caption = ('minute','caption')
            focus.actions = {focus.tab: len(calls)}
            return focus.tab
        focus = self.page('focus', draw)
        for tab in ('next','late','next'):
            focus.tab = tab
            self.assertEqual(focus.show(), tab)
        self.assertEqual(focus.actions, {'next':1})
        self.assertEqual(calls, ['next','late'])
        self.src.invalidate()
        self.assertEqual(focus.show(),'next')
        self.assertEqual(focus.actions, {'next':3})

    def test_continuous_writes_are_bounded_and_next_frame_recovers(self):
        calls = []
        def churn():
            today.actions = {'stale': True}
            calls.append(1)
            store.put('revision.json', len(calls))
            return 'stale'
        today = self.page('today', churn)
        with self.assertRaises(RuntimeError):
            today.show()
        self.assertEqual((len(calls),today.actions),(3,{}))
        today.render = lambda: 'ok'
        self.assertEqual(today.show(),'ok')

    def test_day_boundary_and_periodic_refresh_without_watch_handles(self):
        self.src.close()
        now = dt.datetime(2026,12,31,23,59)
        with patch.object(tabs, 'now', return_value=now):
            start = self.src.refresh()
            self.assertIs(start, self.src.refresh())
        with patch.object(tabs, 'now', return_value=now+dt.timedelta(minutes=1)):
            current = self.src.refresh()
            self.assertIsNot(current, start)
            self.src.expires = 0
            self.assertIsNot(self.src.refresh().cycle, current.cycle)


if __name__ == '__main__':
    unittest.main()
