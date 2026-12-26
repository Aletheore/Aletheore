package main

import (
	"net/http"
	"os/exec"
)

func p01(w http.ResponseWriter, r *http.Request) {
	v := r.FormValue("cmd")
	exec.Command("sh", "-c", v).Run()
}
