package main

import (
	"net/http"
	"os/exec"
)

func n04(w http.ResponseWriter, r *http.Request) {
	switch r.FormValue("cmd") {
	case "a":
		exec.Command("echo", "a").Run()
	case "b":
		exec.Command("echo", "b").Run()
	}
}
