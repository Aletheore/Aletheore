fun f(job: Job) {
  ProcessBuilder("git", "status").start()  // effect: run git
  job.start()  // not an effect
}
