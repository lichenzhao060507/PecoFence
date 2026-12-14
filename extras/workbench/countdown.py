"""Opened only by the explicit add-date button. Dates stay local to DeskPlan."""
import datetime as dt
from pathlib import Path
import sys
import tkinter as tk
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from store import get, put, lock, changed, now


def add(title, value):
    title = title.strip()
    if not title or len(title) > 72:
        raise ValueError('请输入 1 至 72 字的名称')
    try:
        day = dt.datetime.strptime(value.strip(),'%Y-%m-%d').date()
    except ValueError:
        raise ValueError('请使用年-月-日，例如 2027-01-01') from None
    if day < now().date():
        raise ValueError('请选择今天或未来的日期')
    with lock():
        rows = get('countdowns.json',[])
        if any(r['title']==title and r['date']==str(day) for r in rows):
            raise ValueError('该日期已有同名倒计时')
        rows.append(dict(id=uuid.uuid4().hex,title=title,date=str(day)))
        put('countdowns.json',rows)
        changed()


def main():
    w=tk.Tk()
    w.title('添加倒计时')
    w.configure(bg='#252D3C',padx=18,pady=14)
    w.resizable(False,False)
    w.option_add('*Font','{LXGW WenKai} 13')
    def label(text):
        l=tk.Label(w,text=text,fg='#BFE1D8',bg='#252D3C')
        l.pack(anchor='w',pady=(6,4))
        return l
    def entry(value):
        field=tk.Entry(w,width=32,bg='#364153',fg='white',insertbackground='white',relief='flat')
        field.insert(0,value)
        field.pack(ipadx=6,ipady=6)
        return field
    label('事项名称')
    title=entry('')
    label('目标日期')
    date=entry(str(now().date()+dt.timedelta(days=7)))
    error=label('仅保存到这台电脑')
    def save(event=None):
        try:
            add(title.get(),date.get())
        except ValueError as e:
            error.configure(text=str(e),fg='#F0D5C0')
        except (KeyError,TypeError,OSError):
            error.configure(text='记录暂不可写，请稍后重试',fg='#F0D5C0')
        else:
            w.destroy()
    tk.Button(w,text='保存',command=save,bg='#BFE1D8',relief='flat').pack(fill='x',pady=(8,4))
    w.bind('<Return>',save)
    w.bind('<Escape>',lambda event:w.destroy())
    title.focus_set()
    w.mainloop()


if __name__=='__main__':
    main()
