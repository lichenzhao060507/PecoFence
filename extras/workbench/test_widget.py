"""Windows-only DeskPlan regression tests. All notes are temporary."""
from pathlib import Path
from unittest.mock import patch
import datetime as dt
import os
import sys
import tempfile
import unittest

if os.name != 'nt':
    raise unittest.SkipTest('DeskPlan uses Windows file locking')

sys.path.insert(0, str(Path(__file__).resolve().parent))
with tempfile.TemporaryDirectory() as isolated, patch.dict(os.environ, {
        'DESKPLAN_VAULT': isolated, 'LOCALAPPDATA': isolated}):
    import agenda, store, snapshot


class WidgetTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        store.DATA = root / 'data'
        self.vault = store.ROOT = agenda.ROOT = root / 'vault'
        self.tasks = self.vault / 'TaskNotes/Tasks'
        for folder in ('TaskNotes/Tasks', 'TaskNotes/循环任务', '规划', '日历'):
            (self.vault / folder).mkdir(parents=True)
        (self.vault / '现在.md').write_bytes(b'')
        for cached in (snapshot.daily, snapshot.agenda_paths, snapshot.note):
            self.addCleanup(cached.cache_clear)
        self.today = store.now().date().isoformat()

    def test_unsafe_rules_rejected_before_iteration(self):
        start = dt.date(2026, 1, 1)
        with patch.object(agenda, 'rrulestr', side_effect=AssertionError('iterator reached')):
            for raw in ('FREQ=DAILY;INTERVAL=0', 'interval=-1;FREQ=DAILY',
                        'FREQ=WEEKLY;INTERVAL=+00', 'FREQ=DAILY;FREQ=SECONDLY',
                        'FREQ=DAILY;byhour=7', 'RRULE:FREQ=DAILY\nEXRULE:FREQ=DAILY;INTERVAL=0'):
                with self.subTest(raw=raw), self.assertRaises(ValueError):
                    agenda.matches_rule(raw, start, start)

    def test_valid_recurrence(self):
        start = dt.date(2026, 1, 1)
        for rule in ('FREQ=DAILY', 'RRULE:FREQ=WEEKLY;BYDAY=TH', 'FREQ=MONTHLY', 'FREQ=YEARLY',
                     'DTSTART:20260101;FREQ=DAILY;INTERVAL=2', 'DTSTART:20260101\nRRULE:FREQ=DAILY'):
            self.assertTrue(agenda.matches_rule(rule, start, start))
        self.assertFalse(agenda.matches_rule('FREQ=DAILY;INTERVAL=2', start + dt.timedelta(days=1), start))

    def test_bad_rule_skips_only_one_source(self):
        (self.vault / 'TaskNotes/循环任务/bad.md').write_text(
            '---\nstatus: open\nrecurrence: FREQ=DAILY;INTERVAL=0\n---\n', encoding='utf8')
        self.add()
        items, issues, _ = agenda.rows(self.vault, dt.date.fromisoformat(self.today))
        self.assertEqual([row[1] for row in items], ['独立测试'])
        self.assertEqual(issues, 1)

    def test_calendar_preserves_all_timed_rows(self):
        daily=self.vault/'日历'/(self.today+'.md')
        daily.write_text('9:00 A\n11:00 B\n- [ ] 14:00 C\n',encoding='utf8')
        items,issues,_=agenda.rows(self.vault,dt.date.fromisoformat(self.today))
        self.assertEqual([(item[1],item[-1]) for item in items],[('A',-1),('B',-1),('C',2)])
        self.assertEqual(issues,0)

    def test_bad_metadata_and_completed_tasks(self):
        for title,field in [('A','status: completed'),('B','tags: [archived]'),('C','priority: [high]'),('D','recurrence: FREQ=YEARLY;BYEASTER=999')]:
            (self.tasks/(title+'.md')).write_text(f'---\ntitle: {title}\nscheduled: {self.today}\n{field}\n---\n',encoding='utf8')
        items,issues,_=agenda.rows(self.vault,dt.date.fromisoformat(self.today))
        self.assertEqual([(x[1],x[4]) for x in items],[('C','normal')])
        self.assertEqual(issues,1)

    def add(self):
        return store.add('独立测试', self.today, '12:34', 'high')

    def test_duplicate_create_race(self):
        def insert_competitor(src, dst):
            dst.write_bytes(b'other')
            rename(src, dst)
        rename = os.rename
        with patch.object(os, 'rename', side_effect=insert_competitor), self.assertRaises(ValueError):
            self.add()
        self.assertEqual([f.read_bytes() for f in self.tasks.iterdir()], [b'other'])

    def test_failed_sync_leaves_no_partial_file(self):
        with patch.object(os, 'fsync', side_effect=OSError('disk full')), self.assertRaises(OSError):
            self.add()
        self.assertFalse(list(self.tasks.iterdir()))
        p = self.add()
        raw = p.read_bytes()
        with patch.object(os, 'fsync', side_effect=OSError('disk full')), self.assertRaises(OSError):
            store.atomic(p, raw, b'replacement')
        self.assertEqual(p.read_bytes(), raw)
        self.assertEqual(list(self.tasks.iterdir()), [p])

    def test_commit_and_undo_even_with_hint_failure(self):
        with patch.object(store, 'changed', side_effect=PermissionError('revision busy')):
            p = self.add()
            raw = p.read_bytes()
            self.assertIn('独立测试'.encode(), raw)
            self.assertNotIn(b'\r', raw)
            with self.assertRaises(ValueError):
                self.add()
            uid = store.complete(p, store.ident(raw), self.today)
            self.assertIn(b'status: done', p.read_bytes())
            store.undo(uid)
            self.assertEqual(p.read_bytes(), raw)
            p.write_bytes(raw+b'\n')
            with self.assertRaises(ValueError):
                store.complete(p, store.ident(raw), self.today)
            self.assertEqual(p.read_bytes(), raw+b'\n')

    def test_refresh_invalidates_snapshot(self):
        p = self.add()
        raw = p.read_bytes()
        watcher = snapshot.Watch(self.vault)
        self.addCleanup(watcher.close)
        self.assertTrue(watcher.changed(self.today))
        self.assertEqual(snapshot.note(p)[0]['status'], 'open')
        store.complete(p, store.ident(raw), self.today)
        self.assertTrue(watcher.changed(self.today))
        snapshot.note.cache_clear()
        self.assertEqual(snapshot.note(p)[0]['status'], 'done')


if __name__ == '__main__':
    unittest.main(verbosity=2)
