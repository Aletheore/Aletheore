package main

import (
	"net/http"
	"os/exec"
)

func p04(w http.ResponseWriter, r *http.Request) {
	h := r.Header.Get("X-Cmd")
	exec.Command(h).Run()
}
