import Foundation
func f(job: Job) throws {
  try Process.run(URL(fileURLWithPath: "/usr/bin/git"), arguments: ["status"])  // effect: run git
  job.run("git")  // not an effect
}
