package main

import (
	"fmt"
	"net/http"
	"os/exec"
	"strconv"
)

func n03(w http.ResponseWriter, r *http.Request) {
	n, err := strconv.Atoi(r.FormValue("n"))
	if err != nil {
		return
	}
	exec.Command("echo", fmt.Sprint(n)).Run()
}
