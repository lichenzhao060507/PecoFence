"""Local-only projections used by the daily and timer panes."""
import datetime as dt
import json
from pathlib import PureWindowsPath
import re


def timeline(rows, current):
    clock = current.hour * 60 + current.minute
    events = []
    for stamp, title, path, *_ in rows:
        times = [int(h)*60+int(m) for h,m in re.findall(
            r'(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)', str(stamp))]
        if not times:
            continue
        start = times[0]
        end = times[1] if len(times)>1 else start+1
        if end < start:
            end += 1440
        status = ('还有 %d 分' % (start-clock) if start>clock else
                  '进行中' if clock < end else '已过')
        events.append((start, stamp, title, path, status))
    events.append((clock,current.strftime('%H:%M'),'现在',None,''))
    return sorted(events,key=lambda x:(x[0],x[3] is not None))


def reminders(file, today, ahead=0):
    try:
        values = json.loads(file.read_text(encoding='utf-8-sig'))['extra']['deadlines']
    except (OSError, ValueError, KeyError, TypeError):
        return []
    result = []
    if isinstance(values,dict):
        for path,value in values.items():
            try:
                date = dt.date.fromisoformat(value)
                delta = (date-today).days
                if delta <= ahead:
                    label = '今天到期' if not delta else f'逾期 {-delta} 天' if delta<0 else f'还有 {delta} 天'
                    result.append((date,PureWindowsPath(path).name,label))
            except (ValueError,TypeError):
                continue
    return sorted(result)


def totals(log, day, zone, span=7):
    days = {day-dt.timedelta(days=i):[0,0] for i in range(span-1,-1,-1)}
    for rec in log:
        try:
            if rec['mode'] not in ('focus','watch'):
                continue
            end = dt.datetime.fromisoformat(rec['ended'])
            date = end.astimezone(zone).date() if end.tzinfo else end.date()
            if date in days:
                days[date][0] += max(0,int(rec['seconds']))
                days[date][1] += int(rec['mode']=='focus' and bool(rec.get('completed')))
        except (ValueError,TypeError,KeyError,OverflowError):
            continue
    return days


def intensity(seconds):
    return sum(seconds>=threshold for threshold in (1,1800,3600,7200))
