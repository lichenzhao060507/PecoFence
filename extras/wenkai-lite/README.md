# Windows 状态条与崩溃保护

这个目录包含两个独立的可选组件。PecoFence 的构建、启动和更新流程都不会自动安装它们。

## 状态条

`Lite.cs` 在主任务栏左端显示本地 C、D 盘剩余空间。存在多个虚拟桌面时，左键点击编号或按 Ctrl + Alt + 数字可以切换桌面，中键点击编号会关闭相应的虚拟桌面。按下和松开鼠标时必须命中同一编号。切换过程中如果桌面顺序变化、目标偏离或出现其他修饰键，状态条会取消后续操作。

前台窗口切换时，程序通过进程外通知检查任务栏遮挡。常规检查间隔为 650 毫秒，磁盘容量约每 30 秒在后台读取一次。任务栏重建后，程序等它稳定 30 秒再恢复。120 秒内检测到第二次重建就退出。状态条本身若在 10 分钟内发生两次异常，后续启动会暂缓。

在安装了 .NET Framework 4.x 和 64 位 C# 编译器的 Windows 上，从仓库根目录运行以下检查。

```powershell
.\extras\wenkai-lite\AuditTests.ps1
```

脚本将程序和测试编译到本目录的 `build`，用隐藏窗口和模拟输入验证窗口重建、遮挡恢复、桌面导航和异常冷却，最后运行保护脚本自检。测试不会实际切换或关闭桌面。要单独使用状态条，可将 `build\WenKaiLite.exe` 放到当前用户可写的程序目录，确保同一会话只有一个实例。字体使用 LXGW WenKai Mono。

## Explorer 崩溃保护

`Guard.ps1` 适用于使用对应模块名和目录结构的 Windhawk 便携版。先用 `-Test` 验证模拟事件和临时配置文件。用 `-ReplayAt` 加本地时间可只读回放历史事件。无参数运行可能备份并停用实际模块。

| 事件 | 保护动作 |
| --- | --- |
| 120 秒内两次 Explorer 应用错误 | 暂停定制时钟和任务栏样式 |
| 120 秒内至少三次 | 另暂停图标尺寸模块 |
| 未达到上述阈值，但 15 分钟内两次匹配已核实的 XAML 故障 | 仅暂停任务栏样式 |
| 单次错误或证据不足 | 保持原配置 |

XAML 规则要求不同的报告编号、相符的进程路径、模块、错误码和已知故障桶。脚本最迟在故障后约 32 秒补查一次报告。保护动作只供隔离故障，无法据此认定哪个模块导致了最初的崩溃。

部署时将脚本放入当前用户的独立可写目录，首次启用时在同目录创建空的 `guard-start.txt`，用其修改时间限定保护起点。让任务计划程序以当前交互用户的普通权限监听 Application 日志中来源为 Application Error、事件 ID 为 1000、AppName 为 Explorer.exe 的事件，注意实际大小写。重复触发时排队，执行时限至少一分钟。使用系统自带的 Windows PowerShell 主机，避免依赖某个应用的版本目录。

```powershell
$hostPath = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
$scriptPath = (Resolve-Path '.\extras\wenkai-lite\Guard.ps1').Path
& $hostPath -NoLogo -NoProfile -NonInteractive -WindowStyle Hidden -File $scriptPath -Test
```

计划任务使用已部署脚本的绝对路径并去掉测试参数。保护日志和按时间命名的原配置备份保存在脚本目录。排查时分别核对每个模块的处理结果。确认系统稳定后，再根据备份逐个恢复。
