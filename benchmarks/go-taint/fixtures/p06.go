package main

import (
	"net/http"
	"os/exec"
)

func runIt(cmd string) {
	exec.Command("sh", "-c", cmd).Run()
}

func p06(w http.ResponseWriter, r *http.Request) {
	runIt(r.FormValue("cmd"))
}
