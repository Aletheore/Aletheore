package a

import "os/exec"
func f(job Job) {
	exec.Command("git", "status").Run()  // effect: run git
	job.Command("git").Run()  // not an effect
}
