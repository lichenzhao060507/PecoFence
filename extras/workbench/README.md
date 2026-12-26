# DeskPlan 日程与任务写入

`agenda.py` 和 `store.py` 为工作台提供日程读取、任务创建、完成与撤销。运行环境为 Windows、Python 3.11+、PyYAML 和 python-dateutil。安装 pywin32 后可使用文件变化通知。完整桌面面板仍依赖配套的本地 `panel.py` 和 `editor.py`，详见[工作台说明](../../docs/WORKSPACE.md)。

启动脚本前，在宿主进程的环境中将 `DESKPLAN_VAULT` 指向已有笔记库的绝对目录。没有配置目录时会停止加载。日程使用相对目录 `日历`、`TaskNotes/Tasks` 和 `TaskNotes/循环任务`。撤销及版本记录只保存在本机。先在独立样本库验证读写，再连接自己的库。

日程保留同一天多条没有复选框的时间记录，忽略已完成和归档的任务。非法的循环频率和非正间隔会在进入日期迭代前被拒绝。新任务先写入同目录临时文件，刷新到磁盘后再改名，遇到同名文件则保留原件。修改既有文件前校验版本，外部编辑器同时写入时仍有竞争窗口。

从仓库根目录运行以下测试即可检查工作台和日程逻辑。测试用临时目录生成数据，无需提供个人笔记库。

```powershell
python -B -X utf8 -m unittest discover -s extras/workbench -p 'test*.py'
```
