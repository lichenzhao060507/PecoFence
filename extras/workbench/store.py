from pathlib import Path
import threading
import os,json,yaml,hashlib,datetime as dt,re,sys,tempfile,uuid,time,contextlib,msvcrt
from urllib.parse import quote
from agenda import ROOT,ZONE,rows,when,clean
DATA=Path(os.environ['LOCALAPPDATA'])/'PecoFence'/'FuturePanel'
def now():return dt.datetime.now(ZONE)
def ident(s):return hashlib.sha256(s).hexdigest()[:24]
def get(p,default):
    try:return json.loads((DATA/p).read_text(encoding='utf8'))
    except FileNotFoundError:return default
def revision_hint():
    # A missing/busy refresh hint must not make the notes unavailable.
    try:return get('revision.json',0)
    except (ValueError,OSError):return 0
def put(p,value):
    DATA.mkdir(parents=True,exist_ok=True)
    tmp=DATA/(uuid.uuid4().hex+'.tmp')
    try:
        tmp.write_text(json.dumps(value,ensure_ascii=False),encoding='utf8')
        # Windows can deny replacement while a reader briefly holds this file.
        # Only retry our serialized state, never repeat a note edit.
        for delay in (.005,.015,.035,None):
            try:
                os.replace(tmp,DATA/p)
                break
            except PermissionError as e:
                if delay is None or getattr(e,'winerror',None) not in (5,32,33):raise
                time.sleep(delay)
    finally:tmp.unlink(missing_ok=True)
_threads=threading.Lock()
@contextlib.contextmanager
def lock():
    DATA.mkdir(parents=True,exist_ok=True)
    with _threads,(DATA/'desk.lock').open('a+b') as h:
        h.seek(0);msvcrt.locking(h.fileno(),msvcrt.LK_LOCK,1)
        try:yield
        finally:h.seek(0);msvcrt.locking(h.fileno(),msvcrt.LK_UNLCK,1)
def changed():put('revision.json',time.time_ns())
def note_changed():
    # A committed edit remains valid if the optional refresh hint fails.
    # snapshot.Watch also observes vault changes and periodically rescans.
    try:changed()
    except OSError:pass
def checked_note_path(path,root,*,existing):
    if path.suffix!='.md' or not path.resolve(strict=existing).is_relative_to(root) or path.is_symlink():raise ValueError('path')
    return path
def safe(path):
    # Writes always resolve the current root, including before creating a file.
    return checked_note_path(path,ROOT.resolve(),existing=False)
def editable(p):
    safe(p)
    if not any(p.resolve().is_relative_to((ROOT/k).resolve()) for k in ('TaskNotes/Tasks','TaskNotes/循环任务','日历')):raise ValueError('read only')
    if p.stat().st_nlink!=1:raise ValueError('hardlink')
def uri(p):
    return 'obsidian://open?path='+quote(str(safe(p).resolve()),safe='')
def patch(raw,day,line=None):
    text=raw.decode('utf8')
    if line is not None:
        ls=text.splitlines(True)
        ls[line],n=re.subn(r'^(\s*(?:>\s*)*(?:(?:[-+*]|\d+[.)])\s+)?\[)[ /](\]\s*)',r'\1x\2',ls[line])
        if not n:raise ValueError('checkbox')
        return ''.join(ls).encode('utf8')
    h=re.match(r'\A\ufeff?---[ \t]*\r?\n(.*?)(?=^---[ \t]*\r?$)',text,re.M|re.S)
    if not h:raise ValueError('frontmatter')
    old=h[1];m=yaml.safe_load(old)
    if m.get('status') not in ('open','none','in-progress'):raise ValueError('status')
    updates={'dateModified':now().isoformat(timespec='milliseconds')}
    if m.get('recurrence'):
        values=m.get('complete_instances') or []
        if not isinstance(values,list) or any(str(x)[:10]==day for x in values+(m.get('skipped_instances') or [])):raise ValueError('instance')
        updates['complete_instances']=values+[day]
    else:updates.update(status='done',completedDate=day)
    eol='\r\n' if '\r\n' in old else '\n'
    nodes={k.value:v for k,v in yaml.compose(old).value}
    edits=[];append=''
    for key,val in updates.items():
        valstr=yaml.safe_dump(val,allow_unicode=True,default_flow_style=True,width=99999).split('\n...')[0].rstrip()
        if key not in nodes:append+=key+': '+valstr+eol;continue
        node=nodes[key];lo,hi=node.start_mark.index,node.end_mark.index
        if isinstance(node,yaml.SequenceNode) and not node.flow_style:
            if '#' in old[lo:hi]:raise ValueError('commented list')
            lo=old.rfind('\n',0,lo)+1
            valstr='  '+valstr+eol
        if lo==hi:valstr=' '+valstr
        edits.append((lo,hi,valstr))
    new=old+append
    for a,b,v in sorted(edits,reverse=True):new=new[:a]+v+new[b:]
    if yaml.safe_load(new)!={**m,**updates}:raise ValueError('validation')
    return (text[:h.start(1)]+new+text[h.end(1):]).encode('utf8')
def atomic(p,raw,out):
    tmp=None
    try:
        with tempfile.NamedTemporaryFile(dir=p.parent,delete=False,suffix='.tmp',prefix='.desk-') as fp:
            tmp=Path(fp.name);fp.write(out);fp.flush();os.fsync(fp.fileno())
        if raw is None:
            # This Windows-only client uses rename's no-replace behavior for new notes.
            os.rename(tmp,p)
            return
        if p.read_bytes()!=raw:raise ValueError('changed')
        os.replace(tmp,p)
    finally:
        if tmp is not None:tmp.unlink(missing_ok=True)
def complete(p,digest,day,line=None):
    with lock():
        editable(p);raw=p.read_bytes()
        if ident(raw)!=digest or day!=now().date().isoformat():raise ValueError('stale')
        out=patch(raw,day,line)
        (DATA/'undo').mkdir(exist_ok=True)
        uid=uuid.uuid4().hex
        backup=DATA/'undo'/(uid+'.bak');backup.write_bytes(raw)
        put('undo/'+uid+'.json',dict(path=str(p),digest=ident(out)))
        atomic(p,raw,out);note_changed()
        return uid
def undo(uid):
    with lock():
        if not re.fullmatch('[a-f0-9]{32}',uid):raise ValueError()
        info=get('undo/'+uid+'.json',{});p=Path(info['path']);editable(p)
        atomic(p,checked(p,info), (DATA/'undo'/(uid+'.bak')).read_bytes());note_changed()
def checked(p,info):
    raw=p.read_bytes()
    if ident(raw)!=info['digest']:raise ValueError('changed')
    return raw
def add(title,date,timepart,priority):
    title=title.strip()
    if not title or len(title)>120 or '\n' in title:raise ValueError('标题须为 1 至 120 字')
    if priority not in ['normal','high','max','low']:raise ValueError('优先级无效')
    try:
        date=dt.date.fromisoformat(date.strip()).isoformat()
        stamp=date+('T'+dt.datetime.strptime(timepart.strip(),'%H:%M').strftime('%H:%M') if timepart.strip() else '')
    except ValueError:raise ValueError('请按 YYYY-MM-DD 和 HH:MM 填写')
    folder=ROOT/'TaskNotes/Tasks'
    if not folder.is_dir() or not folder.resolve().is_relative_to(ROOT.resolve()):raise ValueError('任务目录不可用')
    slug=re.sub(r'[<>:"/\\|?*\[\]#^\x00-\x1f]',' ',title).strip(' .')[:64]
    with lock():
        p=folder/(date+' '+(slug or '待办')+'.md');safe(p)
        if p.exists():raise ValueError('当天已有同名任务，请修改标题')
        iso=now().isoformat(timespec='milliseconds')
        body=dict(title=title,status='open',priority=priority,scheduled=stamp,due=date,dateCreated=iso,dateModified=iso,tags=['task'])
        text='---\n'+yaml.safe_dump(body,allow_unicode=True,sort_keys=False,width=150)+'---\n'
        try:atomic(p,None,text.encode('utf8'))
        except FileExistsError:raise ValueError('当天已有同名任务，请修改标题') from None
        note_changed()
    return p
