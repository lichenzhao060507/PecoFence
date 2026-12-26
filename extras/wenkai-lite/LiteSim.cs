using System;
using System.IO;
using System.Collections.Generic;
using System.Threading.Tasks;
class LiteSim {
 static int passed;
 static void Check(bool ok,string name){if(!ok)throw new Exception(name);passed++;}
 static int pos;
 static bool idle;
 static string Test(int from,int target,bool close,Action<int> pending=null,bool move=true){
  pos=from; idle=true;
  var keys=new List<byte>();
  DesktopMove.Run(target,close,3,()=>pos,()=>idle,k=>{
   keys.Add(k);
   if(move&&k!=115)pos+=k==39?1:-1;
  },ms=>{if(pending!=null)pending(ms);return Task.FromResult(true);}).GetAwaiter().GetResult();
  return string.Join(",",keys);
 }
 static void Main(){
  Check(Test(1,3,false)=="39,39","right");
  Check(Test(3,1,true)=="37,37,115","close correct");
  Check(Test(1,0,true)==""&&Test(1,4,true)=="","invalid");
  Check(Test(1,1,true,ms=>idle=false)=="","held modifier");
  bool pressed=true;
  DesktopMove.Run(1,true,2,()=>1,()=>!pressed,k=>{throw new Exception("late close");},ms=>{pressed=false;return Task.FromResult(true);}).GetAwaiter().GetResult();
  Check(pressed,"no delayed close on modified middle click");
  Check(Test(2,2,true,ms=>pos=1)=="","manual switch");
  Check(Test(1,2,true,ms=>pos=0)=="39","shell or order changed");
  Check(Test(1,3,true,ms=>idle=false)=="39","modifier after moving");
  Check(Test(1,3,true,ms=>pos=3)=="39","unexpected destination");
  Check(Test(1,2,true,null,false)=="39","timeout");
  Check(Test(0,1,false)=="","unknown current");
  string file=Path.Combine(Path.GetTempPath(),Guid.NewGuid().ToString("N")+".txt");
  try{
   long now=DateTime.UtcNow.Ticks,minute=TimeSpan.FromMinutes(1).Ticks;
   Check(Lite.FailuresAt(file,now).Count==0,"missing");
   File.WriteAllLines(file,new[]{"bad",(now+minute).ToString(),(now-10*minute).ToString()});
   Check(Lite.FailuresAt(file,now).Count==0,"future and stale");
   Lite.RecordFailure(file,now);
   Lite.RecordFailure(file,now+minute);
   Check(Lite.FailuresAt(file,now+minute).Count==2,"cooldown");
   Check(Lite.FailuresAt(file,now+10*minute).Count==1,"expiry");
   using(var locked=File.Open(file,FileMode.Open,FileAccess.ReadWrite,FileShare.None)){
    Lite.RecordFailure(file,now);
    Check(Lite.FailuresAt(file,now).Count==0,"locked");
   }
  }finally{if(File.Exists(file))File.Delete(file);}
  Console.WriteLine("Passed "+passed+" navigation and cooldown checks, no real input");
 }
}
