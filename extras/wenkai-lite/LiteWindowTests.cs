using System;
using System.Reflection;
using System.Windows.Forms;
using System.Runtime.InteropServices;
class LiteWindowTests {
 [DllImport("user32.dll", EntryPoint="GetWindowLongW")] static extern int Style(IntPtr hwnd, int idx);
 static int total=0;
 static void Check(bool pass,string reason){if(!pass)throw new Exception(reason);total++;}
 static void CheckStyle(Form f){
  int style=Style(f.Handle,-20);
  Check(!f.ShowInTaskbar,"ShowInTaskbar");
  Check((style&0x40000)==0,"AppWindow");
  Check((style&0x8000088)==0x8000088,"ToolWindow/Topmost/NoActivate");
  Check(!f.Visible,"Visible");
 }
 [STAThread] public static void Main(){
  var flags=BindingFlags.Instance|BindingFlags.NonPublic;
  var keys=typeof(Lite).GetMethod("KeysFor",flags);
  var recreate=typeof(Control).GetMethod("RecreateHandle",flags);
  using(var f=(Form)Activator.CreateInstance(typeof(Lite),true)){
   CheckStyle(f);
   for(int i=0;i<24;i++){
    IntPtr prev=f.Handle;
    recreate.Invoke(f,null);
    Check(f.Handle!=prev,"new handle");
    CheckStyle(f);
   }
   f.Dispose();
   keys.Invoke(f,new object[]{0});
   Check(f.IsDisposed&&!f.IsHandleCreated,"shutdown");
  }
  Console.WriteLine("Passed "+total+" hidden-window assertions");
 }
}
