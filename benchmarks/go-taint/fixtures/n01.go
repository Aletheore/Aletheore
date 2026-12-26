package main

import (
	"log"
	"net/http"
	"os/exec"
)

func n01(w http.ResponseWriter, r *http.Request) {
	log.Println(r.FormValue("cmd"))
	exec.Command("ls", "-l").Run()
}
