"""Headless regression checks, independent of DeskPlan and personal data."""
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest

import insights
import maintenance as m


class Pages(unittest.TestCase):
    def test_clock(self):
        rows = [('10:00','later','a'),('','untimed','b'),('9:00–09:20','read','c'),
                ('08:00','earlier','d'),('09:10','call','e')]
        view = insights.timeline(rows, dt.datetime(2026,1,1,9,10))
        self.assertEqual([r[2] for r in view],['earlier','read','现在','call','later'])
        self.assertEqual([r[-1] for r in view],['已过','进行中','','进行中','还有 50 分'])

    def test_heat(self):
        log = [dict(mode=mode,seconds=900,completed=True,ended='2026-03-01T16:01:00Z')
               for mode in ('watch','rest','focus')]
        log += [None,{},dict(mode='focus',seconds=1,ended='2026-02-01')]
        date = dt.date(2026,3,2)
        days = insights.totals(log,date,dt.timezone(dt.timedelta(hours=8)),28)
        self.assertEqual(len(days),28)
        self.assertEqual(days[date],[1800,1])
        self.assertEqual(sum(pair[0] for pair in days.values()),1800)
        self.assertEqual([insights.intensity(s) for s in (0,1,1800,3600,7200)],list(range(5)))

    def test_reminders(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/'local.json'
            today = dt.date(2026,1,1)
            self.assertFalse(insights.reminders(p,today))
            p.write_text(json.dumps({'extra':{'deadlines':{
                'C:/test/a.md':'2025-12-31','b':'2026-01-01','c':'2026-01-07',
                'd':'2026-01-08','e':'2026-02-31'}}}),encoding='utf8')
            self.assertEqual([r[1] for r in insights.reminders(p,today)],['a.md','b'])
            self.assertEqual(len(insights.reminders(p,today,6)),3)


class Backup(unittest.TestCase):
    def test_roundtrip_and_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            app,panel = base/'app',base/'panel'
            for name in (*m.REQUIRED,'app/config/scripts/子目录/sample.py','panel/sessions.json'):
                path = base/name
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_text('original',encoding='utf8')
            snap = m.snapshot(app,panel,base/'backup')
            target = app/'config/config.json'
            target.write_bytes(b'edited')
            m.apply(snap,app,panel)
            self.assertEqual(target.read_bytes(),b'original')
            (snap/'app/config/config.json').write_bytes(b'tampered')
            with self.assertRaises(ValueError):
                m.apply(snap,app,panel)
            self.assertEqual(target.read_bytes(),b'original')

    def test_reject_unsafe_paths(self):
        for path in ('a/../../x','/outside','d:/outside','..\\test','a//b'):
            with self.assertRaises(ValueError):
                m.checked(Path.cwd(),path)


if __name__=='__main__':
    unittest.main()
