using System;
using System.Diagnostics;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;

class DiskWorkerTests {
 static int checks;
 static void Check(bool ok,string message){
  if(!ok)throw new Exception(message);
  checks++;
 }
 static void DelayedRead(){
  using(var entered=new ManualResetEvent(false))
  using(var release=new ManualResetEvent(false)){
   Thread worker=null;
   int scans=0;
   using(var reader=new DiskWorker(delegate{
    worker=Thread.CurrentThread;
    Interlocked.Increment(ref scans);
    entered.Set();
    release.WaitOne(5000);
   })){
    Check(reader.Request()&&entered.WaitOne(5000),"worker failed to start");
    Check(worker.IsBackground&&worker!=Thread.CurrentThread,"not a background worker");
    for(int i=0;i<250;i++)Check(!reader.Request(),"queued overlapping read");
    reader.Dispose();
    Check(worker.IsAlive&&!reader.Request(),"shutdown blocked or accepted new reads");
    release.Set();
    Check(worker.Join(5000)&&scans==1,"disposed reader ran another scan");
   }
  }
 }
 static void ReuseAndRetry(){
  Thread first=null;
  int scans=0,changes=0;
  using(var done=new AutoResetEvent(false))
  using(var reader=new DiskWorker(delegate{
   if(first==null)first=Thread.CurrentThread;
   if(first!=Thread.CurrentThread)changes++;
   int n=Interlocked.Increment(ref scans);
   done.Set();
   if(n==1)throw new System.IO.IOException("simulated transient failure");
  })){
   for(int i=0;i<1000;i++){
    if(!SpinWait.SpinUntil(reader.Request,5000)||!done.WaitOne(5000))
     throw new Exception("blocked after scan "+i);
   }
   Check(scans==1000&&changes==0,"worker changed or read count mismatch");
  }
  Check(first.Join(5000),"worker not released");
 }
 [STAThread]static void Main(){
  DelayedRead();
  ReuseAndRetry();
  const BindingFlags flags=BindingFlags.Instance|BindingFlags.NonPublic;
  using(var strip=(Lite)Activator.CreateInstance(typeof(Lite),true)){
   ((System.Windows.Forms.Timer)typeof(Lite).GetField("pulse",flags).GetValue(strip)).Stop();
   var handle=strip.Handle;
   var read=typeof(Lite).GetMethod("ReadSpace",flags);
   var labels=typeof(Lite).GetField("disk",flags);
   read.Invoke(strip,null);
   var watch=Stopwatch.StartNew();
   while(watch.ElapsedMilliseconds<5000&&((string[])labels.GetValue(strip))[0]=="C --"){
    Application.DoEvents();Thread.Sleep(5);
   }
   var names=(string[])labels.GetValue(strip);
   Check(names.Length==2&&names[0].StartsWith("C ")&&names[0].EndsWith("G")&&names[1].StartsWith("D "),"missing disk labels");
   Check(!strip.Visible,"window unexpectedly shown");
   read.Invoke(strip,null);
   strip.Dispose();
   Application.DoEvents();
   Check(!strip.IsHandleCreated&&strip.IsDisposed,"callback recreated window");
  }
  Console.WriteLine("Passed "+checks+" disk checks including 1000 requests, retry and shutdown");
 }
}
