"""Optional DeskPlan panel pages. The host retains its own paths and task editor."""
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import panel as host
import insights
import headlines
from panel import A, B, G, O, S, V, btn, cell, esc, line
from store import ROOT, ZONE, fields, get, lock, now, put, safe, when, changed

HERE = Path(__file__).resolve().parent
PAGES = {
    'today': [('home','今天'), ('timeline','时间轴'), ('due','近期截止'), ('count','倒计时')],
    'clock': [('home','计时'), ('stats','专注统计'), ('heat','热力图')],
    'focus': [('home','任务焦点'), ('clip','剪贴板历史')]
}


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
    for folder in ['TaskNotes/Tasks', 'TaskNotes/循环任务']:
        for path in (ROOT / folder).rglob('*.md'):
            try:
                m = fields(safe(path))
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
            m = fields(safe(path))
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


def totals(log, day):
    return insights.totals(log, day, ZONE)


def clipboard(op, item=''):
    ps = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    proc = subprocess.run([str(ps), '-NoProfile','-NonInteractive','-File',str(HERE/'clip-history.ps1'),op],
                          input=(item+'\n').encode('utf8'),capture_output=True,
                          creationflags=subprocess.CREATE_NO_WINDOW,timeout=9,check=True)
    return json.loads(proc.stdout.decode('utf-8-sig'))


class Pages(host.Panel):
    def __init__(self,kind):
        super().__init__(kind)
        self.section = 'home'
        self.last_clip = []
        self.hide_at = 0
        self.remove_confirm = None

    def show(self):
        self.actions = {}
        if self.section=='clip' and time.time()>=self.hide_at:
            self.last_clip = []
            self.section = 'home'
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
            summary = self.summary()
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
            state = get('timer.json',host.timer_default())
            count = totals(get('sessions.json',[]),day)[day][1]
            return headlines.timer_caption(state,host.elapsed(state,time.time()),count)
        if self.kind=='focus':
            entries = {}
            for _,path in host.plan():
                if path and path.name!='现在.md':
                    m = fields(safe(path))
                    entries[path] = (m.get('状态',''),when(m.get('截止'))[0])
            for _,_,_,path,_ in host.tasks()[0]:
                m = fields(safe(path))
                entries[path] = (m.get('status',''),when(m.get('due'))[0])
            return headlines.focus_caption(entries.values(),day)
        rows,errors,daily = host.rows(ROOT,day)
        done = headlines.done_boxes(safe(daily).read_text(encoding='utf-8-sig'),iso) if daily.is_file() else 0
        for folder in ('TaskNotes/Tasks','TaskNotes/循环任务'):
            for path in (ROOT/folder).rglob('*.md'):
                try:
                    m=fields(safe(path))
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
        return out+['---',line(*(cell(t,'',c,'fill=true') for t,c in zip(('无','<30 分','30+ 分','60+ 分','120+ 分'),colors))),
                    cell('按结束日统计，悬停查看时长。','',S)]

    def stats(self):
        today = now().date()
        days = totals(get('sessions.json',[]),today)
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
        return out+['---',cell('按结束日统计已记录的专注和正计时，不含休息。','',S)]

    def dates(self):
        today = now().date()
        dates, bad = deadlines(today)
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
        out+=['---',cell('点击任务打开来源。文件日期可在右键备注中修改。','',S)]
        return out

    def load_clips(self,op):
        self.last_clip = []
        self.hide_at = time.time()+45
        try:
            data = clipboard(op)
            if data.get('status')=='Success':
                self.last_clip = data.get('entries') or []
                self.tell('只显示部分文字，请留意屏幕隐私。' if op=='preview' else '点一行重新复制，45 秒后自动收起。',45)
            else:
                self.tell('系统历史不可用，请检查 Windows 剪贴板历史开关。',45)
        except Exception:
            self.tell('暂时无法读取系统历史，请稍后刷新。',45)

    def clips(self):
        out = [line(cell('Windows 历史','',V,'fill=true'),btn('短预览','preview'),btn('刷新','reload'),btn('收起','page-home',False,S))]
        for i,rec in enumerate(self.last_clip,1):
            label={'text':'文本','image':'图片'}.get(rec.get('format'),'其他')
            text=esc(rec.get('sample',''))
            out.append(line(cell(str(i).zfill(2),'',S,'width=34'),cell(label+('  '+text+'…' if text else ''),self.key('recopy',rec['id']),G,'fill=true'),cell(esc(rec['stamp']),'',B)))
        if not self.last_clip:
            out.append(cell('暂无可显示的条目。','',S))
        return out

    def handle(self,act):
        if act.startswith('page-') and act[5:] in dict(PAGES[self.kind]):
            self.section=act[5:]
            self.last_clip=[]
            self.until=0
            if self.section=='clip':
                self.load_clips('list')
            return
        if act=='detail' and self.kind=='clock':
            self.section='home'
            self.history=True
            return
        if self.section=='clip':
            if act in ('preview','reload'):
                self.load_clips('preview' if act=='preview' else 'list')
            elif act in self.actions and self.actions[act][0]=='recopy':
                _,args=self.actions[act]
                try:
                    success=clipboard('copy',args[0])['status']=='Success'
                except Exception:
                    success=False
                self.section='home'
                self.last_clip=[]
                self.tell('已复制到剪贴板' if success else '条目已变化或不可用，请刷新。')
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
        super().handle(act)


if __name__=='__main__':
    sys.stdout.reconfigure(newline=chr(10))
    host.Panel=Pages
    host.loop(sys.argv[1])
