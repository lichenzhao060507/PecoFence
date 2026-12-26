$ErrorActionPreference='Stop'
$code=[IO.File]::ReadAllText((Join-Path $PSScriptRoot 'Lite.cs'))
$a=$code.IndexOf('void CheckCover()')
$b=$code.IndexOf('bool showDisk,reading;')
$probe=$code.Substring($a,$b-$a).Replace('!Visible','!fakeVisible').Replace('GetAncestor(WindowFromPoint(pt),2)','fakeCover').Replace('DwmGetWindowAttribute(Handle,14,out cloak,4)','FakeDwm(out cloak)').Replace('SetWindowPos(Handle','FakePos(Handle')
if($probe.Contains('SetWindowPos(') -or !$probe.Contains('FakePos(Handle')){throw 'test substitution'}
$fixture=@'
static bool fakeVisible=true;
static int updates, checks, fakeCloak;
static IntPtr fakeCover;
static int FakeDwm(out int c){c=fakeCloak;return 0;}
static void FakePos(IntPtr w,IntPtr after,int x,int y,int a,int b,int flags){
 if(flags!=0x13 || after!=new IntPtr(-1))throw new Exception("focus/position flags");
 updates++;fakeCover=w;
}
static void AssertSwitch(bool ok,string label){if(!ok)throw new Exception(label);checks++;}
[STAThread]static void RunSwitch(){
 var f=new Lite();
 f.pulse.Stop();
 var hwnd=f.Handle;
 var tray=new IntPtr(180);
 f.activeTray=tray;
 var hook=f.listener;
 AssertSwitch(hook!=IntPtr.Zero,"foreground registration");
 Action fire=delegate{f.WindowSwitched(hook,3,new IntPtr(22),0,0,0,0);};
 fakeCover=tray;
 fire();AssertSwitch(updates==1,"immediate");
 for(int i=0;i<250;i++){fire();AssertSwitch(updates==1,"no unnecessary lift");}
 fakeCover=new IntPtr(4);fire();AssertSwitch(updates==1,"other app");
 fakeCover=tray;fakeCloak=2;fire();AssertSwitch(updates==1,"cloaked");
 fakeCloak=0;fakeVisible=false;fire();AssertSwitch(updates==1,"hidden");
 fakeVisible=true;f.activeTray=IntPtr.Zero;fire();AssertSwitch(updates==1,"recovering");
 f.activeTray=tray;fakeCover=hwnd;fire();
 fakeCover=tray;
 var clock=Stopwatch.StartNew();
 while(updates<2 && clock.ElapsedMilliseconds<900){Application.DoEvents();System.Threading.Thread.Sleep(2);}
 AssertSwitch(updates==2 && !f.settle.Enabled,"delayed");
 AssertSwitch(!f.Visible,"no live window");
 fire();f.Dispose();fire();
 AssertSwitch(f.listener==IntPtr.Zero && !f.IsHandleCreated && updates==2,"disposed");
 Console.WriteLine("switch assertions="+checks+" delayed mock ms="+clock.ElapsedMilliseconds);
}
'@
$code=($code.Substring(0,$a)+$probe+$fixture+$code.Substring($b)).Replace('static void Main(){','static void Main(){RunSwitch();} static void Unused(){')
$mock=Join-Path $env:TEMP ("SwitchFixture-"+[guid]::NewGuid()+".cs")
$exe=[IO.Path]::ChangeExtension($mock,'.exe')
try {
[IO.File]::WriteAllText($mock,$code,[Text.Encoding]::UTF8)
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:exe "/out:$exe" $mock /r:System.Windows.Forms.dll /r:System.Drawing.dll
if($LASTEXITCODE){throw 'compile'}
& $exe
if($LASTEXITCODE){throw 'test'}
} finally {
 foreach($path in $mock,$exe){if(Test-Path -LiteralPath $path){Remove-Item -LiteralPath $path}}
}
