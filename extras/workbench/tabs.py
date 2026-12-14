"""Optional DeskPlan panel pages. The host retains its own paths and task editor."""
import datetime as dt
import json
import base64
import tempfile
import threading
import queue
import atexit
from functools import cache
from snapshot import note, Watch, agenda_paths, daily as daily_note
from pathlib import Path
import subprocess
import sys
import time
import panel as host
import insights
import headlines
from panel import A, B, G, O, S, V, btn, cell, esc, line
from store import ROOT, ZONE, get, lock, now, put, when, changed

HERE = Path(__file__).resolve().parent
PAGES = {
    'today': [('home','今天'), ('timeline','时间轴'), ('due','近期截止'), ('count','倒计时')],
    'clock': [('home','计时'), ('stats','专注统计'), ('heat','热力图')],
    'focus': [('home','任务焦点'), ('clip','剪贴板历史')]
}


# One panel per stream. Only read-side functions are cached.
host.tasks, host.plan, host.rows = map(cache, (host.tasks, host.plan, host.rows))


@cache
def deadlines(today):
    result, bad = [], 0
    seen = set()
    def add(date, title, path):
        iso, stamp = when(date)
        if not iso:
            return
        day = dt.date.fromisoformat(iso)
        if day < today or (day, path) in seen:
            return
        seen.add((day, path))
        result.append((day, stamp, str(title), path))
    for path in agenda_paths(ROOT):
        try:
            m = note(path)[0]
            if m.get('status') in ('done','cancelled','canceled','archived','completed') or 'archived' in (m.get('tags') or []):
                continue
            due = m.get('due')
            if not due:
                continue
            if m.get('recurrence') and any(when(d)[0] == when(due)[0] for k in ('complete_instances','skipped_instances') for d in (m.get(k) or [])):
                continue
            add(due, m.get('title') or path.stem, path)
        except Exception:
            bad += 1
    try:
        for _, path in host.plan():
            if not path or path.name == '现在.md':
                continue
            m = note(path)[0]
            if str(m.get('状态','')) in ('已完成','完成','已取消','已归档','放弃','等结果','已结束'):
                continue
            add(m.get('截止'), m.get('title') or path.stem, path)
    except Exception:
        bad += 1
    return sorted(result, key=lambda r:(r[0],r[1] or '23:59',r[2])), bad


def elapsed_text(seconds):
    mins = max(0, int(seconds)) // 60
    if mins >= 60:
        return f'{mins//60} 小时 {mins%60} 分'
    return f'{mins} 分钟' if mins or not seconds else '不足 1 分钟'


def start_reader(events):
    proc = subprocess.Popen([str(HERE/'clip-history.exe')], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    def read():
        try:
            for raw in proc.stdout:
                events.put((proc, json.loads(raw)))
                del raw
        finally:
            events.put((proc, {'status':'Closed'}))
    threading.Thread(target=read, daemon=True).start()
    return proc


class Pages(host.Panel):
    def __init__(self,kind):
        super().__init__(kind)
        self.section = 'home'
        self.events = queue.SimpleQueue()
        self.reader = self.pending = None
        self.last_clip = []
        self.pictures = None
        self.caption = None
        self.watch = None
        if kind != 'clock':
            self.watch = Watch(ROOT)
            atexit.register(self.watch.close)
        self.hide_at = 0
        self.remove_confirm = None

    def show(self):
        self.actions = {}
        if self.pending and time.monotonic() >= self.timeout:
            self.close_reader()
            self.tell('读取超时，请刷新。',45)
        if self.section=='clip' and time.monotonic()>=self.hide_at:
            self.handle('page-home')
        if self.section!='clip' and self.watch and self.watch.changed(now().date()):
            for read in (host.tasks, host.plan, host.rows, daily_note, deadlines, note, agenda_paths):
                if hasattr(read, 'cache_clear'):
                    read.cache_clear()
            self.caption = None
        if self.section=='home':
            out = getattr(self,self.kind)()
            if self.kind=='today':
                out = self.file_dates(0)[:4]+out
        elif self.section=='timeline':
            current = now()
            rows,errors,_ = host.rows(ROOT,current.date())
            events = insights.timeline(rows,current)
            out = [line(cell('今日定时事项   ·   '+str(len(events)-1)+' 项','',B,'fill=true bold=true'),btn('刷新','refresh'))]
            for _,stamp,title,path,status in events:
                if path is None:
                    out.append(cell('━━  '+stamp+'  现在  ━━','',A,'bold=true'))
                else:
                    out.append(line(cell(esc(stamp),'',B,'width=125'),
                                    cell(esc(title),self.key('open',path),S if status=='已过' else G,'fill=true'),
                                    cell(status,'',O if status=='进行中' else A)))
            if len(events)==1:
                out.append(cell('今天没有标明时间的安排。全天事项在「今天」。','',S))
            if errors:
                out.append(cell('部分来源读取失败','',O))
        elif self.section in ('stats','heat'):
            self.clock()  # Continue advancing the timer and recording completed sessions.
            out = self.stats() if self.section=='stats' else self.heat()
        elif self.section=='clip':
            out = self.clips()
        else:
            out = self.dates()
        nav = line(*(btn(label,'page-'+page,self.section==page,V if page=='home' else A) for page,label in PAGES[self.kind]))
        if time.time()<self.until and self.notice:
            out.insert(0,cell(self.notice,'',O,'bold=true'))
        result = [nav,' | pane='+self.section+' hidden=true','---']+out[:287]
        try:
            minute = now().replace(second=0, microsecond=0)
            if self.section!='clip' and (self.kind=='clock' or not self.caption or self.caption[0]!=minute):
                self.caption = minute, self.summary()
            summary = self.caption[1] if self.caption else ''
        except Exception:
            # An inaccessible task source must not disable panel actions.
            summary = ''
        if summary:
            result.append('@summary '+summary+' | hidden=true')
        return '\n'.join(result)

    def summary(self):
        current = now()
        day = current.date()
        iso = day.isoformat()
        if self.kind=='clock':
            if hasattr(self,'timer_state'):
                state, count = self.timer_state, self.timer_count
            else:
                state = get('timer.json',host.timer_default())
                count = insights.totals(get('sessions.json',[]),day,ZONE)[day][1]
            return headlines.timer_caption(state,host.elapsed(state,time.time()),count)
        if self.kind=='focus':
            entries = {}
            for _,path in host.plan():
                if path and path.name!='现在.md':
                    m = note(path)[0]
                    entries[path] = (m.get('状态',''),when(m.get('截止'))[0])
            for _,_,_,path,_ in host.tasks()[0]:
                m = note(path)[0]
                entries[path] = (m.get('status',''),when(m.get('due'))[0])
            return headlines.focus_caption(entries.values(),day)
        rows,errors,daily = host.rows(ROOT,day)
        done = headlines.done_boxes(daily_note(daily)[0],iso) if daily.is_file() else 0
        for path in agenda_paths(ROOT):
            try:
                m=note(path)[0]
                if 'archived' in (m.get('tags') or []):
                    continue
                if m.get('recurrence'):
                    done += any(when(x)[0]==iso for x in m.get('complete_instances') or [])
                elif m.get('status') in ('done','completed'):
                    dates=[when(m.get(k))[0] for k in ('scheduled','due')]
                    done += iso in dates or (not any(dates) and when(m.get('completedDate'))[0]==iso)
            except Exception:
                errors+=1
        return headlines.day_caption(rows,done,current)+('  *' if errors else '')

    def file_dates(self,ahead):
        rows = insights.reminders(HERE.parents[1]/'workbench-local.json',now().date(),ahead)
        return [line(cell(label,'',O,'width=99'),cell('文件 · '+esc(name),'',G,'fill=true'),
                     cell(date.isoformat(),'',S)) for date,name,label in rows]

    def heat(self):
        today = now().date()
        days = list(insights.totals(get('sessions.json',[]),today,ZONE,28).items())
        colors = ('#818895','#96A5B4','#9DBDC6','#AAD7CE','#D6F5DE')
        count = sum(bool(secs) for _,(secs,_) in days)
        out = [cell(f'近 28 天   ·   专注 {count} 天   ·   '+elapsed_text(sum(x[0] for _,x in days)),'',A,'bold=true'),
               line(*(cell('周'+'一二三四五六日'[d.weekday()],'',S,'fill=true') for d,_ in days[:7]))]
        for i in range(0,28,7):
            cells = []
            for day,(secs,n) in days[i:i+7]:
                color = colors[insights.intensity(secs)]
                label = '今' if day==today else day.strftime('%d')
                tip = f'{day.isoformat()}  {elapsed_text(secs)}  {n} 个番茄'
                cells.append(cell(('■ ' if secs else '· ')+label,'',color,f'fill=true bold=true tooltip="{tip}"'))
            out.append(line(*cells))
        return out+['---',line(*(cell(t,'',c,'fill=true') for t,c in zip(('无','<30 分','30+ 分','60+ 分','120+ 分'),colors)))]

    def stats(self):
        today = now().date()
        days = insights.totals(get('sessions.json',[]),today,ZONE)
        seconds = sum(v[0] for v in days.values())
        count = sum(v[1] for v in days.values())
        out = [line(cell('今天   '+elapsed_text(days[today][0]),'',A,'fill=true bold=true'),
                    cell(str(days[today][1])+' 个番茄','',G),btn('今日明细','detail',False,B)),
               cell(f'近 7 天   {elapsed_text(seconds)}    ·    {count} 个番茄','',V),'---']
        peak = max(1,max(v[0] for v in days.values()))
        for date,(secs,n) in days.items():
            units = max(1,round(12*secs/peak)) if secs else 0
            label = '今天' if date==today else date.strftime('%m-%d')
            out.append(line(cell(label,'',A if date==today else S,'width=60'),
                            cell('━'*units if units else '·','',B,'fill=true'),
                            cell(elapsed_text(secs),'',G),cell(f'{n} 个','',S)))
        return out

    def dates(self):
        today = now().date()
        dates, bad = deadlines(today)
        dates = list(dates)
        out = []
        if self.section=='due':
            files=self.file_dates(6)
            end=today+dt.timedelta(days=6)
            dates=[x for x in dates if x[0]<=end]
            out.append(line(cell(f'7 天内任务 {len(dates)}   ·   文件含逾期 {len(files)}','',B,'fill=true bold=true'),btn('刷新','refresh')))
            out.extend(files)
        else:
            custom=get('countdowns.json',[])
            for rec in custom:
                try:
                    dates.append((dt.date.fromisoformat(rec['date']),'',rec['title'],rec['id']))
                except (ValueError,KeyError,TypeError):
                    bad+=1
            dates.sort(key=lambda x:(x[0]<today,x[0],x[1] or '23:59'))
            out.append(line(cell('按自然日倒计时','',B,'fill=true'),btn('＋ 添加日期','newDate',True),btn('刷新','refresh',False,S)))
        if not dates:
            out.append(cell('未来 7 天没有明确截止日期的未完成事项。' if self.section=='due' else '还没有倒计时，可手动添加日期。','',S))
        for day,stamp,title,path in dates:
            delta=(day-today).days
            label=('今天' if not delta else '明天' if delta==1 else f'剩 {delta} 天' if delta>0 else f'已过 {-delta} 天')
            local = isinstance(path,str)
            cells=[cell(label,'',O if delta<=1 else A,'bold=true width=90'),
                   cell(esc(title),'' if local else self.key('open',path),G,'fill=true tooltip="'+esc(title)+'"'),
                   cell(day.strftime('%m-%d' if day.year==today.year else '%Y-%m-%d')+(' '+stamp if stamp else ''),'',S)]
            if local:
                armed=self.remove_confirm and self.remove_confirm[0]==path and self.remove_confirm[1]>time.time()
                cells.append(btn('确认移除' if armed else '移除',self.key('dropDate',path),False,O))
            out.append(line(*cells))
        if bad:
            out.append(cell(f'{bad} 个来源暂不可用','',O))
        return out

    def close_reader(self):
        proc, self.reader, self.pending = self.reader, None, None
        if proc and proc.poll() is None:
            proc.kill()

    def clear_clips(self):
        if self.pending:
            self.close_reader()
        self.last_clip.clear()
        if self.pictures:
            self.pictures.cleanup()
            self.pictures = None

    def request(self, command):
        self.clear_clips()
        self.notice = ''
        self.hide_at = time.monotonic()+45
        self.until = 0
        self.pending = command.split(' ',1)[0]
        self.timeout = time.monotonic()+9
        try:
            if not self.reader or self.reader.poll() is not None:
                self.reader = start_reader(self.events)
            self.reader.stdin.write((command+'\n').encode('utf8'))
            self.reader.stdin.flush()
        except OSError:
            self.close_reader()
            self.tell('剪贴板助手不可用，请刷新。')

    def receive(self, proc, data):
        # Discard replies queued before a tab switch, refresh or timeout.
        if proc is not self.reader or not self.pending:
            return
        status = data['status']
        op = self.pending
        if status!='More':
            self.pending = None
        if op=='copy':
            self.handle('page-home')
            self.tell('已复制到剪贴板' if status=='Success' else '条目已变化或不可用，请刷新。')
        elif status not in ('Success','More'):
            self.tell('系统历史不可用，请检查 Windows 剪贴板历史开关。',45)
        else:
            for item in data.get('entries',[]):
                blob = item.pop('thumb',None)
                if blob:
                    if not self.pictures:
                        self.pictures = tempfile.TemporaryDirectory(prefix='PecoPreview-',ignore_cleanup_errors=True)
                    path = Path(self.pictures.name) / f'{len(self.last_clip)}.png'
                    path.write_bytes(base64.b64decode(blob,validate=True))
                    item['path'] = path
                self.last_clip.append(item)

    def clips(self):
        out = [line(cell(f'剪贴板  {len(self.last_clip)}','',V,'fill=true'),btn('刷新','reload'),btn('收起','page-home',False,S))]
        for rec in self.last_clip:
            key = self.key('recopy',rec['id'])
            preview = []
            if 'path' in rec:
                preview.append(cell('',key,G,f'image="{rec["path"]}" width=116 height=64'))
            label = esc(rec.get('sample') or '') or '空白内容'
            out.append(line(*preview,cell(label,key,G,'fill=true tooltip="'+label+'"'),cell(esc(rec['stamp']),key,B)))
        if self.pending:
            out.append(cell('复制中…' if self.pending=='copy' else '读取中…','',S))
        elif not self.last_clip and (not self.notice or time.time()>=self.until):
            out.append(cell('暂无可显示的条目。','',S))
        return out

    def handle(self,act):
        if isinstance(act,tuple):
            return self.receive(*act)
        if act.startswith('page-') and act[5:] in dict(PAGES[self.kind]):
            self.section=act[5:]
            self.until=0
            if self.section=='clip':
                self.request('preview')
            else:
                self.clear_clips()
            return
        if act=='detail' and self.kind=='clock':
            self.section='home'
            self.history=True
            return
        if self.section=='clip':
            if act=='reload':
                self.request('preview')
            elif act in self.actions and self.actions[act][0]=='recopy':
                self.request('copy '+self.actions[act][1][0])
            return
        if self.section=='count' and act=='newDate':
            if not self.child or self.child.poll() is not None:
                self.child=subprocess.Popen([sys.executable,'-I','-B','-X','utf8',str(HERE/'countdown.py')],creationflags=subprocess.CREATE_NO_WINDOW,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            return
        if self.section=='count' and act in self.actions and self.actions[act][0]=='dropDate':
            key=self.actions[act][1][0]
            if self.remove_confirm and self.remove_confirm[0]==key and self.remove_confirm[1]>time.time():
                with lock():
                    put('countdowns.json',[r for r in get('countdowns.json',[]) if r['id']!=key])
                    changed()
                self.remove_confirm=None
                self.tell('已移除本地倒计时')
            else:
                self.remove_confirm=(key,time.time()+6)
                self.tell('再次点击确认移除',6)
            return
        if self.watch and act=='refresh':
            self.watch.version = None
        try:
            super().handle(act)
        except Exception:
            if self.watch:
                self.watch.version = None
            raise


def run(kind):
    panel = Pages(kind)
    def read():
        for line in sys.stdin:
            panel.events.put(line.strip())
        panel.events.put(None)
    threading.Thread(target=read,daemon=True).start()
    if kind=='focus':
        try:
            panel.reader = start_reader(panel.events)
        except OSError:
            pass  # Retry on demand.
    last = 0
    previous = revision = None
    try:
        while True:
            try:
                act = panel.events.get(timeout=.5)
            except queue.Empty:
                act = ''
            if act is None:
                break
            try:
                rev = get('timer.json',{}) if kind=='clock' else get('revision.json',0)
                interval = 2 if panel.until>last or panel.section=='clip' else 25
                if kind=='clock' and rev.get('start'):
                    interval = .9
                if not act and revision==rev and time.time()-last<interval:
                    continue
                if act:
                    try:
                        panel.handle(act)
                    except Exception:
                        panel.tell('记录已变化或暂不可写，已重新读取')
                out = panel.show()
                revision, last = rev, time.time()
            except Exception:
                out = '暂时无法读取，请点击重试 | action=refresh'
            if out!=previous:
                print('~~~\n'+out,flush=True)
                previous = out
    finally:
        panel.clear_clips()
        panel.close_reader()


if __name__=='__main__':
    sys.stdout.reconfigure(newline=chr(10))
    run(sys.argv[1])
