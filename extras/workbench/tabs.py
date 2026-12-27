"""Optional DeskPlan panel pages. The host retains its own paths and task editor."""
import datetime as dt
import json
import threading
import queue
from snapshot import note, Watch, View, per_view, agenda_paths, daily as daily_note
from pathlib import Path
import subprocess
import sys
import time
import panel as host
import insights
import headlines
from panel import A, B, G, O, S, V, btn, cell, esc, line
from store import ROOT, ZONE, get, lock, now, put, when, changed, revision_hint

HERE = Path(__file__).resolve().parent
PAGES = {
    'today': [('home','今天'), ('timeline','时间轴'), ('due','近期截止'), ('count','倒计时')],
    'clock': [('home','计时'), ('stats','专注统计'), ('heat','热力图')],
    'focus': [('home','任务焦点'), ('clip','剪贴板历史')]
}


# One panel per stream. Only read-side functions are cached.
host.tasks, host.plan, host.rows = map(per_view, (host.tasks, host.plan, host.rows))


@per_view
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
            try:
                m = note(path)[0]
                if str(m.get('状态','')) in ('已完成','完成','已取消','已归档','放弃','等结果','已结束'):
                    continue
                add(m.get('截止'), m.get('title') or path.stem, path)
            except Exception:
                bad += 1
    except Exception:
        bad += 1
    return sorted(result, key=lambda r:(r[0],r[1] or '23:59',r[2])), bad


def elapsed_text(seconds):
    mins = max(0, int(seconds)) // 60
    if mins >= 60:
        return f'{mins//60} 小时 {mins%60} 分'
    return f'{mins} 分钟' if mins or not seconds else '不足 1 分钟'


class Sources(Watch):
    """One coherent revision for both task views. Clock ticks never wait on note I/O."""
    def __init__(self):
        super().__init__(ROOT)
        self.lock = threading.Lock()
        self.epoch = 0
        self.view = None

    def refresh(self):
        # Serialize only the watcher and the revision swap. Never hold this
        # lock across directory walks, parsing, rendering or output.
        with self.lock:
            if self.changed(now().date()):
                self.epoch += 1
                self.view = View(self.epoch, self.version[1], self.cycle)
            return self.view

    def invalidate(self):
        with self.lock:
            self.version = None


class Pages(host.Panel):
    def __init__(self,kind,sources=None):
        super().__init__(kind)
        self.section = 'home'
        self.sources = sources or Sources()
        self.caption = self.remove_confirm = None
        self.epoch = -1
        self.frames = {}

    def nav(self):
        return line(*(btn(label,'page-'+page,self.section==page,V if page=='home' else A)
                      for page,label in PAGES[self.kind]))

    def show(self, pending=None):
        if self.kind=='clock':
            return self.render()
        original_page = self.page
        for _ in range(3):
            view = self.sources.refresh()
            if self.epoch != view.epoch:
                if pending:
                    pending()
                    pending = None
                self.epoch = view.epoch
                self.page = original_page
                self.caption = None
                self.frames.clear()
            if self.last and time.time() - self.last[1] >= 300:
                self.last = None
            reuse = self.kind=='focus' and not self.page and not self.last and time.time() >= self.until
            # A complete cached frame needs no I/O or second revision read.
            if reuse and self.caption and self.tab in self.frames:
                text, self.actions = self.frames[self.tab]
                self.revision = view.revision
                return text
            with view.use():
                text = self.render()
            if self.sources.refresh() is view:
                if reuse:
                    self.frames[self.tab] = text, self.actions
                self.revision = view.revision
                return text
        # A continuous edit storm must not monopolize this stream or publish
        # buttons bound to an obsolete digest. The worker will retry later.
        self.actions = {}
        self.page = original_page
        raise RuntimeError('sources changed repeatedly during render')

    def render(self):
        self.actions = {}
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
            self.clock()  # Update timer and record any completed session.
            log = getattr(self, 'sessions', None)
            out = getattr(self,self.section)(get('sessions.json',[]) if log is None else log)
        else:
            out = self.dates()
        if time.time()<self.until and self.notice:
            out.insert(0,cell(self.notice,'',O,'bold=true'))
        result = [self.nav(),' | pane='+self.section+' hidden=true','---']+out[:287]
        try:
            minute = now().replace(second=0, microsecond=0)
            if self.kind=='clock' or not self.caption or self.caption[0]!=minute:
                self.caption = minute, self.summary()
            summary = self.caption[1]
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
            state, count = self.timer_state, self.timer_count
            return headlines.timer_caption(state,host.elapsed(state,time.time()),count)
        if self.kind=='focus':
            entries = {}
            for _,path in host.plan():
                if path and path.name!='现在.md':
                    try:
                        m = note(path)[0]
                        entries[path] = (m.get('状态',''),when(m.get('截止'))[0])
                    except Exception:
                        continue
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

    def heat(self,log):
        today = now().date()
        days = list(insights.totals(log,today,ZONE,28).items())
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

    def stats(self,log):
        today = now().date()
        days = insights.totals(log,today,ZONE)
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

    def handle(self,act):
        if act in ('@copied','@expired'):
            self.tell('已复制到剪贴板' if act=='@copied' else '条目已变化或不可用，请刷新。')
            return
        if act.startswith('page-') and act[5:] in dict(PAGES[self.kind]) and act!='page-clip':
            self.section=act[5:]
            self.until=0
            return
        if act=='detail' and self.kind=='clock':
            self.section='home'
            self.history=True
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
        if act=='refresh':
            self.sources.invalidate()
        super().handle(act)


def run():
    # Each logical stream has its own action queue. Publish only whole frames.
    sources = Sources()
    output = threading.Lock()
    queues = {}
    threads = []

    def worker(kind, inbox):
        panel = Pages(kind,sources)
        previous = revision = None
        last, opened = 0, True

        def emit(text):
            with output:
                print(json.dumps((kind,text),ensure_ascii=False),flush=True)

        def waiting():
            frame = panel.nav()+'\n | pane='+panel.section+' hidden=true\n---\n读取中… | color=#B8BEC7'
            if panel.caption:
                frame += '\n@summary '+panel.caption[1]+' | hidden=true'
            emit(frame)

        while True:
            active = kind=='clock' and revision and revision.get('start')
            delay = 1 if active else 2 if panel.until else 25 if opened else 60
            try:
                act = inbox.get(timeout=max(.05,min(1 if opened else 4,last+delay-time.monotonic())))
            except queue.Empty:
                act = ''
            if act is None:
                return
            if act in ('@open','@rolled'):
                opened = act=='@open'
                if not opened:
                    continue
            if act=='@attach':
                previous = None
            switch = act.startswith('page-') or act in ('plan','late','next')
            try:
                if not act and time.monotonic()-last < delay-.01:
                    current = get('timer.json',host.timer_default()) if kind=='clock' else revision_hint()
                    if revision == current:
                        continue
                if act and act not in ('@attach','@open'):
                    try:
                        panel.handle(act)
                    except Exception:
                        sources.invalidate()
                        panel.tell('记录已变化或暂不可写，已重新读取')
                out = panel.show(waiting if switch else None)
                revision = panel.timer_state if kind=="clock" else panel.revision
            except Exception:
                panel.actions = {}
                revision = None
                out = '暂时无法读取，请点击重试 | action=refresh'
            if out!=previous or switch:
                emit(out)
                previous = out
            if panel.until <= time.time():
                panel.until = 0
            last = time.monotonic()

    try:
        for raw in sys.stdin:
            kind,sep,act=raw.rstrip('\r\n').partition('\t')
            if sep and kind in PAGES:
                if kind not in queues:
                    queues[kind] = queue.SimpleQueue()
                    threads.append(threading.Thread(target=worker,args=(kind,queues[kind]),daemon=True))
                    threads[-1].start()
                queues[kind].put(act)
    finally:
        for inbox in queues.values():
            inbox.put(None)
        for t in threads:
            t.join()
        sources.close()


if __name__=='__main__':
    sys.stdout.reconfigure(newline=chr(10))
    run()
