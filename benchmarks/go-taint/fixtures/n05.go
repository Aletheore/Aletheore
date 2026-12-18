package main

import (
	"net/http"
	"os/exec"
)

func n05(w http.ResponseWriter, r *http.Request) {
	v := r.FormValue("cmd")
	v = "fixed"
	exec.Command("sh", "-c", v).Run()
}
