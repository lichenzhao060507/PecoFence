"""Local portable snapshots. Invoked by the workbench or via Python --backup."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from ctypes import wintypes

FILES = ('pecofence.exe','pecofence-cli.exe','pecofence-shell.exe','pecofence-watchdog.exe',
         'WebView2Loader.dll','maintenance.py','config/config.json','config/workbench-local.json')
TREES = ('config/scripts','config/themes','config/scripts-data')
PANEL = ('timer.json','sessions.json','countdowns.json','revision.json')
REQUIRED = ('app/pecofence.exe','app/pecofence-cli.exe','app/config/config.json')
HIDDEN = getattr(subprocess,'CREATE_NO_WINDOW',0)

def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()

def checked(root, relative):
    parts = relative.split('/')
    if any(not part or part in ('.','..') or ':' in part or '\\' in part for part in parts):
        raise ValueError('无效的备份路径')
    path = root.joinpath(*parts)
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError('备份路径越界')
    return path

def inventory(app,panel):
    for name in FILES:
        path = checked(app,name)
        if path.is_file():
            yield 'app/'+name,path
    for tree in TREES:
        for path in checked(app,tree).rglob('*'):
            key = path.relative_to(app).as_posix()
            if '__pycache__' in path.parts or path.suffix in ('.tmp','.pyc') or path.is_symlink():
                continue
            if path.is_file():
                yield 'app/'+key,checked(app,key)
    for name in PANEL:
        path = checked(panel,name)
        if path.is_file():
            yield 'panel/'+name,path

def verify(folder):
    manifest=json.loads((folder/'manifest.json').read_text(encoding='utf8'))
    if not all(k in manifest for k in REQUIRED):
        raise ValueError('快照缺少必要文件')
    for key,expected in manifest.items():
        root,name=key.split('/',1)
        if not (root=='app' and (name in FILES or name.startswith(tuple(t+'/' for t in TREES))) or root=='panel' and name in PANEL):
            raise ValueError('快照包含未知路径')
        if digest(checked(folder,key))!=expected:
            raise ValueError('备份完整性校验失败')
    return manifest

def run_cli(app,*args):
    p=subprocess.run([str(app/'pecofence-cli.exe'),*args],capture_output=True,
                     check=True,timeout=30,creationflags=HIDDEN)
    return json.loads(p.stdout.decode('utf-8-sig'))

def snapshot(app,panel,base,live=False):
    base.mkdir(parents=True,exist_ok=True)
    dest=base/(time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])
    with tempfile.TemporaryDirectory(dir=base,prefix='.stage-') as td:
        tmp=Path(td)/'snapshot'
        manifest={}
        for key,path in inventory(app,panel):
            target=checked(tmp,key)
            target.parent.mkdir(parents=True,exist_ok=True)
            if live and key=='app/config/config.json':
                run_cli(app,'config','export',str(target))
            else:
                shutil.copy2(path,target)
            manifest[key]=digest(target)
        (tmp/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf8')
        verify(tmp)
        tmp.rename(dest)
    return dest

def apply(folder,app,panel):
    manifest=verify(folder)
    for key in manifest:
        root,name=key.split('/',1)
        target=checked(app if root=='app' else panel,name)
        target.parent.mkdir(parents=True,exist_ok=True)
        stage=target.with_name(target.name+'.'+uuid.uuid4().hex+'.part')
        try:
            shutil.copy2(checked(folder,key),stage)
            if digest(stage)!=manifest[key]:
                raise ValueError('快照在恢复期间发生变化')
            os.replace(stage,target)
        finally:
            stage.unlink(missing_ok=True)

def close_portable(app):
    info=run_cli(app,'status')
    if Path(info['configPath']).resolve()!=(app/'config/config.json').resolve():
        raise ValueError('正在运行的实例与备份目录不一致')
    user=ctypes.WinDLL('user32')
    user.FindWindowW.argtypes = [wintypes.LPCWSTR,wintypes.LPCWSTR]
    user.SendMessageTimeoutW.argtypes = [wintypes.HWND,wintypes.UINT,wintypes.WPARAM,
                                        wintypes.LPARAM,wintypes.UINT,wintypes.UINT,
                                        ctypes.POINTER(ctypes.c_size_t)]
    user.FindWindowW.restype=wintypes.HWND
    hwnd=user.FindWindowW('PecoFence.Control',None)
    pid=wintypes.DWORD()
    user.GetWindowThreadProcessId(wintypes.HWND(hwnd),ctypes.byref(pid))
    if not hwnd or pid.value!=info['pid']:
        raise RuntimeError('未能确认运行实例')
    kernel=ctypes.WinDLL('kernel32')
    kernel.OpenProcess.restype=wintypes.HANDLE
    handle=kernel.OpenProcess(0x100000,False,pid.value)
    if not handle:
        raise RuntimeError('无法等待应用退出')
    try:
        reply=ctypes.c_size_t()
        for msg,wparam in ((0x11,0),(0x16,1)):
            ok=user.SendMessageTimeoutW(wintypes.HWND(hwnd),msg,wparam,1,2,8000,ctypes.byref(reply))
            if not ok or (msg==0x11 and not reply.value):
                raise RuntimeError('应用未确认保存')
        if kernel.WaitForSingleObject(wintypes.HANDLE(handle),15000)!=0:
            raise RuntimeError('正在等待程序退出')
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))

def start(app):
    proc=subprocess.Popen([str(app/'pecofence.exe'),'--portable'],cwd=app,creationflags=HIDDEN)
    for _ in range(20):
        time.sleep(1)
        if proc.poll() is not None:
            break
        try:
            if run_cli(app,'status')['pid']==proc.pid:
                return
        except Exception:
            continue
    if proc.poll() is None:
        close_portable(app)
    raise RuntimeError('未能确认启动')

def restore(folder,app,panel,base):
    verify(folder)
    if not run_cli(app,'config','check',str(folder/'app/config/config.json'))['ok']:
        raise ValueError('备份配置无效')
    close_portable(app)
    rollback=None
    try:
        rollback=snapshot(app,panel,base)
        apply(folder,app,panel)
        start(app)
    except Exception:
        if rollback:
            apply(rollback,app,panel)
        start(app)
        raise

def main():
    app=Path(__file__).resolve().parent
    data=Path(os.environ['LOCALAPPDATA'])/'PecoFence'
    panel=data/'FuturePanel'
    base=data/'WorkbenchBackups'
    if sys.argv[1:]==['--backup']:
        print(snapshot(app,panel,base,True))
        return
    from tkinter import messagebox, Tk
    win=Tk()
    win.withdraw()
    try:
        if sys.argv[1:]==['restore']:
            folders=sorted((p for p in base.glob('20*') if (p/'manifest.json').is_file()),key=lambda p:p.stat().st_mtime)
            if not folders:
                raise ValueError('还没有工作台备份')
            selected=folders[-1]
            if not messagebox.askyesno('恢复最近一次本机备份',f'{selected.name}\n将重启 PecoFence，覆盖同名程序、设置、组件和个人记录。\n自动保留当前版本。请先结束计时并关闭编辑器。'):
                return
            restore(selected,app,panel,base)
            messagebox.showinfo('工作台','已恢复并重启。')
        else:
            folder=snapshot(app,panel,base,True)
            messagebox.showinfo('备份完成',str(folder))
    except Exception as exc:
        messagebox.showerror('工作台操作未完成',str(exc))
    finally:
        win.destroy()

if __name__=='__main__':
    main()
