package main

import "os/exec"

func n02() {
	exec.Command("ls", "-l").Run()
}
