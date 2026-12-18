package main

import (
	"fmt"
	"net/http"
	"os/exec"
)

func p12(w http.ResponseWriter, r *http.Request) {
	v := r.FormValue("dir")
	s := fmt.Sprintf("ls %s", v)
	exec.Command("sh", "-c", s).Run()
}
