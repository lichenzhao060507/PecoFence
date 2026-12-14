"""Privacy-preserving summaries. No task names or clipboard data in the header."""
import datetime as dt
import re


def done_boxes(text, day):
    fence = None
    front = False
    count = 0
    for index, raw in enumerate(text.splitlines()):
        line = raw.strip().lstrip('> ').strip()
        if not index and line == '---':
            front = True
            continue
        if front:
            if line == '---':
                front = False
            continue
        if line.startswith(('~~~','```')):
            if not fence:
                fence = line[:3]
            elif fence == line[:3]:
                fence = None
            continue
        if fence or len(line)>2000:
            continue
        if not re.match(r'^(?:(?:[-+*]|\d+[.)])\s+)?\[[xX]\]\s*\S',line):
            continue
        dates = re.findall(r'[⏳📅]\s*(\d{4}-\d\d-\d\d)',line)
        if not dates or day in dates:
            count += 1
    return count


def day_caption(rows, done, current):
    time = current.strftime('%H:%M')
    future = [str(row[0])[:5] for row in rows if row[0] and str(row[0])[:5]>time]
    result = f'已完成 {done}/{done+len(rows)}'
    return result + ('  ·  下一项 '+min(future) if future else '')


def focus_caption(entries, today):
    last = (today+dt.timedelta(days=2)).isoformat()
    active = soon = 0
    for status, date in entries:
        if status in ('已完成','完成','已取消','已归档','放弃','等结果','已结束',
                      'done','completed','cancelled','canceled','archived'):
            continue
        active += status in ('进行中','in-progress')
        soon += today.isoformat()<=date<=last
    return f'进行中 {active}  ·  临近截止 {soon}'


def timer_caption(state, elapsed, count):
    mode = state['mode']
    length = {'watch':0, 'focus':1500, 'rest':300}[mode]
    seconds = max(0,length-int(elapsed)) if length else max(0,int(elapsed))
    label = {'watch':'正计时 ', 'rest':'休息 ', 'focus':'🍅 '}[mode]
    if elapsed and not state['start']:
        label = '暂停 '+label
    return f'{label}{seconds//60:02d}:{seconds%60:02d}  ·  今日 {count} 次'
