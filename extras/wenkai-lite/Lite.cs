using System;
using System.Drawing;
using System.Windows.Forms;
using System.Runtime.InteropServices;
using System.Collections.Generic;
using System.IO;
using Microsoft.Win32;
using System.Linq;
using System.Diagnostics;
using System.Threading.Tasks;
using Monitor = System.Threading.Monitor;
using Thread = System.Threading.Thread;

// The ~30s gap between reads lets .NET Framework retire pool workers.
// Keep one sleeping reader. No queued reads, no UI waits for a slow volume.
sealed class DiskWorker : IDisposable {
 readonly object gate = new object();
 readonly Action scan;
 Thread thread;
 bool requested, stopped;
 internal DiskWorker(Action scan) { this.scan=scan; }

 internal bool Request() {
  lock(gate) {
   if(stopped || requested)return false;
   if(thread==null) {
    thread=new Thread(Run){IsBackground=true,Name="Disk space"};
    thread.Start();
   }
   requested=true;
   Monitor.Pulse(gate);
   return true;
  }
 }
 void Run() {
  while(true) {
   lock(gate) {
    while(!stopped && !requested)Monitor.Wait(gate);
    if(stopped)return;
   }
   // An unhandled exception on a background thread would bypass the UI's
   // crash guard. Keep the last reading and allow the next scheduled retry.
   try{scan();}
   catch(Exception error){Lite.Log("Disk read failed: "+error.GetType().Name);}
   lock(gate)requested=false;
  }
 }
 public void Dispose() {
  lock(gate) {
   stopped=true;
   Monitor.Pulse(gate);
  }
 }
}

// Called by the existing UI timer. No external hooks, event-log polls or helper process.
sealed class ShellRecovery {
 public enum Action { Active, Wait, Resume, Stop }
 IntPtr window;
 uint owner;
 long lastChange = -1, stableSince = -1;
 bool recovering;
 public Action Observe(IntPtr tray, uint pid, long nowMs) {
  if (tray == IntPtr.Zero || pid == 0) {
   // A missing shell is not another crash. Discard any incomplete stable period.
   if (recovering) stableSince = -1;
   return Action.Wait;
  }
  if (window == IntPtr.Zero) {
   window = tray; owner = pid;
   return Action.Active;
  }
  if (tray != window || pid != owner) {
   if (lastChange >= 0 && nowMs - lastChange <= 120000) return Action.Stop;
   window = tray; owner = pid;
   lastChange = stableSince = nowMs;
   recovering = true;
   return Action.Wait;
  }
  if (!recovering) return Action.Active;
  if (stableSince < 0) stableSince = nowMs;
  if (nowMs - stableSince < 30000) return Action.Wait;
  recovering = false;
  return Action.Resume;
 }
}
// Separate the key sequence from Windows I/O so tests never send actual keystrokes.
static class DesktopMove {
 internal static async Task Run(int target,bool close,int count,Func<int> read,Func<bool> idle,Action<byte> send,Func<int,Task> delay){
  if(target<1||target>count||count<2||(close&&!idle()))return;
  int expected=read();
  if(expected<1||expected>count)return;
  for(int i=0;i<50&&!idle();i++)await delay(25);
  while(read()==expected&&idle()){
   if(expected==target){
    if(close){
     await delay(180);
     if(read()==target&&idle()){send(0x73);await delay(650);}
    }
    return;
   }
   int step=expected<target?1:-1;
   send((byte)(step>0?39:37));
   for(int i=0;i<25&&read()==expected;i++)await delay(35);
   expected+=step;
   if(read()!=expected)return;
   await delay(120);
  }
 }
}
class Lite:Form {
const string user=@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\",vd=user+@"Explorer\VirtualDesktops";
static object Val(string path,string name){return Registry.GetValue(path,name,null);}
[DllImport("user32.dll")] static extern IntPtr FindWindow(string name,string title);
[DllImport("user32.dll")] static extern IntPtr WindowFromPoint(Point pt);
[DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr h,int flag);
[DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr h,out RECT r);
[DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr p);
[DllImport("user32.dll")] static extern int GetDpiForWindow(IntPtr h);
[DllImport("user32.dll")] static extern bool RegisterHotKey(IntPtr h,int id,uint mod,uint key);
[DllImport("user32.dll")] static extern bool UnregisterHotKey(IntPtr h,int id);
[DllImport("user32.dll")] static extern void keybd_event(byte key,byte scan,uint flags,UIntPtr extra);
[DllImport("user32.dll")] static extern short GetAsyncKeyState(int key);
delegate void ForegroundEvent(IntPtr hook,uint evt,IntPtr hwnd,int obj,int child,uint tid,uint time);
[DllImport("user32.dll")] static extern IntPtr SetWinEventHook(uint first,uint last,IntPtr module,ForegroundEvent callback,uint pid,uint thread,uint flags);
[DllImport("user32.dll")] static extern bool UnhookWinEvent(IntPtr hook);
struct RECT{public int L,T,R,B;}
static void Key(byte k,bool up){keybd_event(k,0,up?2u:0u,UIntPtr.Zero);}
static void Chord(byte k,bool ctrl){Key(91,false);if(ctrl)Key(17,false);Key(k,false);Key(k,true);if(ctrl)Key(17,true);Key(91,true);}
static string SessionPath(){
 using(var process=Process.GetCurrentProcess())return user+@"Explorer\SessionInfo\"+process.SessionId+@"\VirtualDesktops";
}
static readonly string sessionPath=SessionPath();
static int Current(byte[] x){
 if(x==null||x.Length<=16)return 1;
 var c=Val(vd,"CurrentVirtualDesktop") as byte[] ?? Val(sessionPath,"CurrentVirtualDesktop") as byte[];
 if(c!=null&&c.Length==16)for(int i=0;i<x.Length/16;i++)if(x.Skip(i*16).Take(16).SequenceEqual(c))return i+1;
 return 0;
}
static byte[] DesktopOrder(){return Val(vd,"VirtualDesktopIDs") as byte[];}
static bool IdleModifiers(){
 return GetAsyncKeyState(16)>=0&&GetAsyncKeyState(17)>=0&&GetAsyncKeyState(18)>=0&&GetAsyncKeyState(91)>=0&&GetAsyncKeyState(92)>=0;
}
bool switching;
async void Go(int target,byte[] order,bool close){
 if(switching||order==null||order.Length!=desktops*16||activeTray==IntPtr.Zero)return;
 var tray=activeTray;
 switching=true;
 try{
  await DesktopMove.Run(target,close,desktops,delegate{
   if(Disposing||IsDisposed||activeTray!=tray||FindWindow("Shell_TrayWnd",null)!=tray)return 0;
   var now=DesktopOrder();
   return now!=null&&order.SequenceEqual(now)?Current(now):0;
  },IdleModifiers,key=>Chord(key,true),Task.Delay);
 }finally{switching=false;}
}
static readonly Color ice=Color.FromArgb(116,200,255),normal=Color.FromArgb(197,207,223),ok=Color.FromArgb(137,212,188),warn=Color.FromArgb(232,191,137),bad=Color.FromArgb(237,147,147);
string diskTip=""; int desktops,current; float scale;
string[] disk={"C --","D --"};Color[] dc={normal,normal};
ToolTip tip=new ToolTip{InitialDelay=300,ReshowDelay=150,AutoPopDelay=8000,ShowAlways=true};
List<Tuple<Rectangle,int>> zones=new List<Tuple<Rectangle,int>>();
int Zone(Point p){foreach(var x in zones)if(x.Item1.Contains(p))return x.Item2;return -1;}
protected override bool ShowWithoutActivation{get{return true;}}
protected override CreateParams CreateParams {
 get {
  var p=base.CreateParams;
  const int AppWindow=0x40000, ToolWindow=0x80, NoActivate=0x08000000, Topmost=8;
  p.ExStyle=(p.ExStyle & ~AppWindow) | ToolWindow | NoActivate | Topmost;
  return p;
 }
}
int Px(int n){return (int)Math.Round(n*scale);}
void Cell(Graphics g,string s,int x,int y,int width,int height,Color color,int zone){
var box=new Rectangle(Px(x),y,Px(width),height);
TextRenderer.DrawText(g,s,Font,box,color,TextFormatFlags.NoPadding|TextFormatFlags.VerticalCenter|TextFormatFlags.HorizontalCenter|TextFormatFlags.SingleLine);
zones.Add(Tuple.Create(box,zone));}
protected override void OnPaint(PaintEventArgs e){zones.Clear();Row(e.Graphics);}
int Row(Graphics g){
int x=3,n=desktops>1?Math.Min(9,desktops):0;
int step=31;for(int id=1;id<=n;id++){

if(g!=null){
int side=Math.Min(Px(step-3),Height-4),y=(Height-side)/2;
if(id>0&&id==current)using(var br=new SolidBrush(Color.FromArgb(45,63,82)))g.FillRectangle(br,Px(x),y,side,side);
Cell(g,id.ToString(),x,y,step-3,side,id==current?ice:normal,id);}
x+=step;}
if(showDisk)for(int i=0;i<2;i++){
 if(g!=null)Cell(g,disk[i],x,0,86,Height,dc[i],10+i);
 x+=86;
}
return x+3;}
int pressedZone=-1;
MouseButtons pressedButton;
byte[] pressedOrder;
protected override void OnMouseDown(MouseEventArgs e){
 base.OnMouseDown(e);
 pressedZone=Zone(e.Location);
 pressedButton=e.Button;
 pressedOrder=pressedZone>=1&&pressedZone<=9?DesktopOrder():null;
}
protected override void OnMouseCaptureChanged(EventArgs e){
 if(!Capture)pressedOrder=null;
 base.OnMouseCaptureChanged(e);
}
protected override void OnMouseUp(MouseEventArgs e){
 var order=pressedOrder;pressedOrder=null;
 int zone=Zone(e.Location);
 if(zone==pressedZone&&order!=null&&pressedButton==e.Button&&(e.Button==MouseButtons.Middle||e.Button==MouseButtons.Left))
  Go(zone,order,e.Button==MouseButtons.Middle);
 base.OnMouseUp(e);
}
protected override void WndProc(ref Message msg){
 if(msg.Msg==786){
  long id=msg.WParam.ToInt64();
  if(id>=1&&id<=9&&bound[id])Go((int)id,DesktopOrder(),false);
  return;
 }
 base.WndProc(ref msg);
}
long retryKeysAt=long.MaxValue;
bool[] bound=new bool[10];int registered;
IntPtr keysWindow;
void KeysFor(int n){
n=Math.Min(9,n);
if(n>0)keysWindow=Handle;
for(int i=registered;i>n;i--){if(bound[i])UnregisterHotKey(keysWindow,i);bound[i]=false;}
for(int i=1;i<=n;i++)if(!bound[i]){bound[i]=RegisterHotKey(keysWindow,i,0x4003,(uint)(48+i));if(bound[i]||i>registered)Log("Ctrl Alt "+i+" "+bound[i]);}
registered=n;
retryKeysAt=bound.Skip(1).Take(n).All(v=>v)?long.MaxValue:uptime.ElapsedMilliseconds+15000;}
protected override void OnHandleDestroyed(EventArgs e){
 // Releasing a shortcut must never create another window during shutdown.
 KeysFor(0);keysWindow=IntPtr.Zero;
 base.OnHandleDestroyed(e);
}
internal static void Log(string s){try{File.AppendAllText(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"strip.log"),s+Environment.NewLine);}catch{}}
[DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr h,IntPtr after,int x,int y,int w,int ht,int flags);

// Out-of-process foreground notifications run on this UI thread. No code in Explorer.
const uint Foreground=3, OutOfContextSkipOwn=2;
readonly ForegroundEvent onSwitch;
readonly Timer settle=new Timer{Interval=135};
IntPtr listener,activeTray;
void CheckCover(){
 if(activeTray==IntPtr.Zero||!IsHandleCreated||!Visible||IsDisposed||Disposing)return;
 var pt=new Point(Left+5,Top+10);
 if(GetAncestor(WindowFromPoint(pt),2)!=activeTray)return;
 int cloak;
 if(DwmGetWindowAttribute(Handle,14,out cloak,4)!=0||cloak!=0)return;
 // Keep size, position and focus. Never show a hidden strip.
 SetWindowPos(Handle,new IntPtr(-1),0,0,0,0,0x13);
}
void WindowSwitched(IntPtr hook,uint evt,IntPtr hwnd,int obj,int child,uint tid,uint time){
 if(listener==IntPtr.Zero||activeTray==IntPtr.Zero||hwnd==IntPtr.Zero||IsDisposed||Disposing)return;
 try{
 CheckCover();
 // The shell can change z-order after the notification. Coalesce rapid switches.
 settle.Stop();settle.Start();
 }catch(Exception ex){
  // Native callbacks must not propagate managed exceptions across the boundary.
  Log("Foreground callback disabled: "+ex.GetType().Name);
  UnhookWinEvent(listener);listener=IntPtr.Zero;
  if(!IsDisposed&&!Disposing)settle.Stop();
 }
}

bool showDisk;
readonly DiskWorker reader;
int tick;
readonly ShellRecovery recovery = new ShellRecovery();
readonly Stopwatch uptime = Stopwatch.StartNew();
[DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h,out uint pid);
Timer pulse=new Timer{Interval=650};
[DllImport("dwmapi.dll")]static extern int DwmGetWindowAttribute(IntPtr h,int attr,out int val,int len);
protected override void OnMouseMove(MouseEventArgs e){
 int z=Zone(e.Location);
 Cursor=z>=1&&z<=9?Cursors.Hand:Cursors.Default;
 string t=z>=10?diskTip:z>0?"左键切换，中键关闭":"";
 if(tip.GetToolTip(this)!=t)tip.SetToolTip(this,t);
}
void ReadSpace(){reader.Request();}
void ScanVolumes(){
 var names=new[]{"C --","D --"};var colors=new[]{normal,normal};string info="";
 for(int i=0;i<2;i++){
 string name=i==0?"C":"D";
 try{
 var d=new DriveInfo(name);
 if(d.DriveType!=DriveType.Fixed||!d.IsReady)continue;
 double f=d.AvailableFreeSpace/1073741824.0,total=d.TotalSize/1073741824.0,pct=f*100/total;
 names[i]=name+" "+f.ToString("0.0")+"G";colors[i]=pct<5?bad:pct<10?warn:normal;
 info+=String.Format("{0} 盘  可用 {1:0.0} / {2:0.0} GiB   {3:0.0}%\n",name,f,total,pct);
 }catch(IOException){}catch(UnauthorizedAccessException){}catch(System.Security.SecurityException){}
 }
 try{
  BeginInvoke((Action)delegate{
   if(Disposing||IsDisposed)return;
   if(!disk.SequenceEqual(names)||!dc.SequenceEqual(colors)){disk=names;dc=colors;Invalidate();}
   diskTip=info.Trim();
  });
 }catch(InvalidOperationException){} // Handle destroyed or recreated during the read.
}
void UpdateStrip(){
 RECT r=new RECT(); IntPtr tray=FindWindow("Shell_TrayWnd",null);
 uint pid=0;
 if(tray!=IntPtr.Zero && GetWindowRect(tray,out r) && r.B-r.T>=20 && r.R>r.L)
  GetWindowThreadProcessId(tray,out pid);
 var state=recovery.Observe(tray,pid,uptime.ElapsedMilliseconds);
 activeTray=IntPtr.Zero;
 if(state==ShellRecovery.Action.Stop){
  Log(DateTime.Now+" Taskbar rebuilt twice within 120s; stopping");
  Application.Exit();return;
 }
 if(state==ShellRecovery.Action.Wait){
  if(Visible){Hide();Log(DateTime.Now+" Taskbar unavailable or changed; waiting");}
  if(registered!=0)KeysFor(0);
  return;
 }
 if(state==ShellRecovery.Action.Resume){
  Log(DateTime.Now+" Taskbar stable 30s; resuming");
  ReadSpace();
 }
 float dpi=Math.Max(1,GetDpiForWindow(tray)/96f);
 var order=DesktopOrder();
 int n=order==null?1:Math.Max(1,order.Length/16),c=Current(order);
 bool changed=desktops!=n||current!=c||scale!=dpi;
 if(scale!=dpi){scale=dpi;var old=Font;Font=new Font("LXGW WenKai Mono",Px(15),FontStyle.Regular,GraphicsUnit.Pixel);if(tick>0)old.Dispose();}
 if(registered!=Math.Min(9,n)||uptime.ElapsedMilliseconds>=retryKeysAt)KeysFor(n);
 desktops=n;current=c;
 int limit=(r.R-r.L)/4;
 showDisk=true;if(Px(Row(null))>limit)showDisk=false;
 var box=new Rectangle(r.L+3,r.T,Px(Row(null)),r.B-r.T);
 if(box.Width>limit){Hide();return;}
 if(tick++%46==0)ReadSpace();
 int cloak;
 if(changed&&Visible&&DwmGetWindowAttribute(Handle,14,out cloak,4)==0&&cloak!=0){Hide();RecreateHandle();KeysFor(n);}
 if(Bounds!=box)Bounds=box;
 if(!Visible){Show();SetWindowPos(Handle,new IntPtr(-1),0,0,0,0,0x53);}
 activeTray=tray;
 CheckCover();
if(changed){Invalidate();Log(DateTime.Now+" desk "+c+"/"+n+" "+Bounds);}
}
Lite(){
 reader=new DiskWorker(ScanVolumes);
 ShowInTaskbar=false;FormBorderStyle=FormBorderStyle.None;TopMost=true;
 StartPosition=FormStartPosition.Manual;DoubleBuffered=true;BackColor=Color.FromArgb(25,27,36);
 onSwitch=WindowSwitched;
 settle.Tick+=delegate{settle.Stop();CheckCover();};
 listener=SetWinEventHook(Foreground,Foreground,IntPtr.Zero,onSwitch,0,0,OutOfContextSkipOwn);
 if(listener==IntPtr.Zero)Log(DateTime.Now+" Foreground event unavailable; using pulse");
 pulse.Tick+=delegate{UpdateStrip();};pulse.Start();
}
protected override void Dispose(bool disposing){
 if(disposing&&!IsDisposed){
  reader.Dispose();
  activeTray=IntPtr.Zero;
  if(listener!=IntPtr.Zero){UnhookWinEvent(listener);listener=IntPtr.Zero;}
  settle.Stop();settle.Dispose();pulse.Stop();pulse.Dispose();tip.Dispose();KeysFor(0);
 }
 base.Dispose(disposing);
}
protected override void OnFormClosed(FormClosedEventArgs e){
 base.OnFormClosed(e);
 if(Application.MessageLoop)Application.ExitThread();
}
internal static List<string> FailuresAt(string file,long now){
 try{
  return File.ReadLines(file).Where(s=>{long t;return long.TryParse(s,out t)&&t>0&&t<=now&&now-t<TimeSpan.FromMinutes(10).Ticks;}).Take(2).ToList();
 }catch(IOException){}catch(UnauthorizedAccessException){}
 return new List<string>();
}
internal static void RecordFailure(string file,long now){
 var recent=FailuresAt(file,now);
 recent.Add(now.ToString());
 try{File.WriteAllLines(file,recent);}
 catch(IOException){Log("Cannot write failure history");}
 catch(UnauthorizedAccessException){Log("Cannot write failure history");}
}
[STAThread]static void Main(){
 SetProcessDpiAwarenessContext((IntPtr)(-4));
 bool first;
 using(var gate=new System.Threading.Mutex(true,"Local\\WenKaiLite",out first)){
 if(!first)return;
 string file=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"failures.txt");
 if(FailuresAt(file,DateTime.UtcNow.Ticks).Count>=2){Log("cooldown");return;}
 Application.SetUnhandledExceptionMode(UnhandledExceptionMode.ThrowException);
 try{using(var f=new Lite()){Application.Run();}}
 catch(Exception ex){Log(ex.ToString());RecordFailure(file,DateTime.UtcNow.Ticks);}
 }
}
}
