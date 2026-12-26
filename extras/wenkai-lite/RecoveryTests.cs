using System;
using Mode = ShellRecovery.Action;
class RecoveryTests {
 static int checks;
 static ShellRecovery state;
 static void Expect(long ms, int tray, uint owner, Mode wanted) {
  var actual=state.Observe(new IntPtr(tray),owner,ms);
  if(actual!=wanted)throw new Exception("t="+ms+" got "+actual+"; expected "+wanted);
  checks++;
 }
 static void Main() {
  state=new ShellRecovery();
  Expect(0,0,0,Mode.Wait);
  Expect(650,1,10,Mode.Active);
  Expect(1300,1,0,Mode.Wait);
  Expect(1950,1,10,Mode.Active);
  Expect(2600,2,10,Mode.Wait);
  Expect(32599,2,10,Mode.Wait);
  Expect(32600,2,10,Mode.Resume);
  Expect(33250,2,10,Mode.Active);
  Expect(33900,2,10,Mode.Active);
  Expect(122600,2,11,Mode.Stop);
  state=new ShellRecovery();
  Expect(0,1,10,Mode.Active);
  Expect(1000,1,11,Mode.Wait);
  Expect(30000,0,0,Mode.Wait);
  Expect(35000,1,11,Mode.Wait);
  Expect(64999,1,11,Mode.Wait);
  Expect(65000,1,11,Mode.Resume);
  Expect(65010,1,11,Mode.Active);
  Expect(121001,3,12,Mode.Wait);
  Expect(125000,0,0,Mode.Wait);
  Expect(130000,4,13,Mode.Stop);
  Console.WriteLine("Passed: "+checks+" recovery assertions");
 }
}
