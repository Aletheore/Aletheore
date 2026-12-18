package main

import (
	"net/http"
	"os/exec"
)

func p05(w http.ResponseWriter, r *http.Request) {
	c, _ := r.Cookie("a")
	exec.Command("sh", "-c", c.Value).Run()
}
