import os,re,hashlib
from pathlib import Path
from functools import lru_cache
from urllib.parse import quote
from datetime import datetime,date,time,timedelta,timezone
import yaml
from dateutil.rrule import rrulestr
ROOT = Path(os.environ['DESKPLAN_VAULT'])
if not ROOT.is_absolute() or not ROOT.is_dir():
    raise ValueError('DESKPLAN_VAULT must point to an existing absolute vault directory')
ZONE=timezone(timedelta(hours=8))
ACC='#E9CBA4'; FG='#EAE7F1'; SUB='#CFCBD9'; WARM='#DFB9B5'
CLOCK=r'(?:[01]?\d|2[0-3])[:：][0-5]\d'
TIME=re.compile(r'^('+CLOCK+r')(?:\s*[-–—~至]\s*('+CLOCK+r'))?\s*(.*)$')
def clean(s):
    s=re.sub(r'!?(?:\[\[)([^\]]+)\]\]',lambda m:m[1].split('|')[-1],str(s))
    s=re.sub(r'\[([^\]]+)\]\([^)]*\)',r'\1',s)
    s=re.sub(r'\s+',' ',s.replace('|','｜').replace('**','')).strip()
    return s[:99]+'…' if len(s)>100 else s
def hm(s):
    a,b=s.replace('：',':').split(':')
    return a.zfill(2)+':'+b
def when(value):
    s=str(value or '')
    if not s:return '', ''
    if isinstance(value,datetime) and value.tzinfo:s=str(value.astimezone(ZONE))
    found=re.match(r'^(\d{4}-\d\d-\d\d)(?:[ T]('+CLOCK+'))?',s)
    return (found[1],hm(found[2]) if found[2] else '') if found else ('','')
def matches_rule(raw,day,start):
    raw=str(raw).strip()
    # Only cache the pure calendar predicate. Completion and skip lists change
    # independently and are checked before every lookup in rows().
    return (_cached_rule if len(raw) <= 4096 else _matches_rule)(raw,day,start)

def _matches_rule(raw,day,start):
    match=re.match(r'^DTSTART[:=](\d{8})(?:T\d{6}Z?)?;',raw)
    if match:
        start=datetime.strptime(match[1],'%Y%m%d').date()
        raw=raw[match.end():]
    if day<start:return False
    if raw == 'FREQ=DAILY':return True
    # Check every rule, including EXRULE. A zero step can hang dateutil's iterator.
    fields=re.split(r'[:;\s]+',raw.upper())
    freqs=[f for f in fields if f.startswith('FREQ=')]
    if not freqs or any(f not in ('FREQ=DAILY','FREQ=WEEKLY','FREQ=MONTHLY','FREQ=YEARLY') for f in freqs):
        raise ValueError('unsupported frequency')
    for f in fields:
        if f.startswith('INTERVAL=') and int(f[9:])<=0:raise ValueError('invalid interval')
        if f.startswith(('BYSECOND=','BYMINUTE=','BYHOUR=')):raise ValueError('subdaily rule')
    raw=re.sub(r'UNTIL=(\d{8})T\d{6}Z?',r'UNTIL=\1',raw)
    rr=rrulestr(raw,dtstart=datetime.combine(start,time()))
    return bool(rr.between(datetime.combine(day,time()),datetime.combine(day,time.max),inc=True))

_cached_rule = lru_cache(maxsize=256)(_matches_rule)

def rows(root,day):
    iso=day.isoformat()
    daily=root/'日历'/(iso+'.md')
    items=[];issues=0
    def add(title,path,stamp='',tag='',priority='normal',line=None):
        text=clean(title)
        m=TIME.match(text)
        if m and not stamp:
            stamp=hm(m[1])+('–'+hm(m[2]) if m[2] else '')
            text=m[3].strip(' ：:')
        if not text:return
        if not isinstance(priority,str):priority='normal'
        items.append((stamp,text,path,tag,priority,line))
    from snapshot import agenda_paths, note, daily as read_daily
    issues+=sum(not (root/k).is_dir() for k in ('TaskNotes/Tasks','TaskNotes/循环任务'))
    for file in sorted(agenda_paths(root)):
        try:
            m=note(file)[0]
            if not m or m.get('status') in ('done','cancelled','canceled','archived','completed') or 'archived' in (m.get('tags') or []):continue
            scheduled,st=when(m.get('scheduled'))
            due,dt=when(m.get('due'))
            recurring=m.get('recurrence')
            if recurring:
                if any(when(x)[0]==iso for key in ('complete_instances','skipped_instances') for x in m.get(key) or []):continue
                if not matches_rule(recurring,day,date.fromisoformat(scheduled or due or iso)):continue
                stamp=st;tag='循环'
            else:
                if iso not in (scheduled,due):continue
                stamp=(st if scheduled==iso else '') or (dt if due==iso else '')
                tag='到期' if due==iso else ''
            title=m.get('title') or file.stem
            if recurring and not stamp:
                t=re.match(r'^每(?:天|日|周[一二三四五六日天])\s*('+CLOCK+r')\s*(.+)',title)
                if t:stamp=hm(t[1]);title=t[2]
            add(title,file,stamp,tag,m.get('priority'))
        except (ValueError,TypeError,AttributeError,OverflowError,IndexError,OSError,yaml.YAMLError):issues+=1
    if daily.is_file() and daily.resolve().is_relative_to(root.resolve()):
        section='';fence=None;front=False
        for n,line in enumerate(read_daily(daily)[0].splitlines()):
            s=line.strip().lstrip('> ').strip()
            if n==0 and s=='---':front=True;continue
            if front:
                if s=='---':front=False
                continue
            if s.startswith(('```','~~~')):
                if fence==s[:3]:fence=None
                elif fence is None:fence=s[:3]
                continue
            if fence or len(s)>2000:continue
            if s.startswith('#'):section=s;continue
            s=re.sub(r'^(?:[-+*]|\d+[.)])\s+','',s)
            box=re.match(r'^\[(.)\]\s*(.*)',s)
            if box and box[1] not in (' ','/'):continue
            if box:s=box[2]
            if not box and not TIME.match(s):continue
            if re.search(r'[✅❌]\s*\d{4}-\d{2}-\d{2}',s):continue
            dates=re.findall(r'[⏳📅]\s*(\d{4}-\d\d-\d\d)',s)
            if dates and iso not in dates:continue
            add(re.sub(r'[⏳📅]\s*\d{4}-\d\d-\d\d','',s),daily,line=n if box else -1)
    def order(it):
        stamp,title,path,tag,prio,_=it
        return stamp or '99',{'到期':0,'':1,'循环':2}[tag],{'high':0,'normal':1,'low':2}.get(prio,1),title
    return sorted(items,key=order),issues,daily
