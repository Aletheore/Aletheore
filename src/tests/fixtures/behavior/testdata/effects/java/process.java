class S { Job job;
  void f() throws Exception {
    Runtime.getRuntime().exec("git status");  // effect: run git
    job.exec("git status");  // not an effect
  }
}
