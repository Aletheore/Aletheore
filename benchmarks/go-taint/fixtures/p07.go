package main

import (
	"net/http"
	"os/exec"

	"github.com/gorilla/mux"
)

func p07(w http.ResponseWriter, r *http.Request) {
	id := mux.Vars(r)["id"]
	exec.Command("sh", "-c", id).Run()
}
