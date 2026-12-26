package main

import (
	"net/http"
	"os/exec"
)

func p02(w http.ResponseWriter, r *http.Request) {
	v := r.PostFormValue("cmd")
	exec.Command("bash", "-c", "echo "+v).Run()
}
