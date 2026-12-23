using System.Diagnostics;
class S { Job job;
  void F() {
    Process.Start("git", "status");  // effect: run git
    job.Start("git");  // not an effect
  }
}
