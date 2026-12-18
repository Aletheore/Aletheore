package main

import (
	"encoding/json"
	"net/http"
	"os/exec"
)

type req struct{ Cmd string }

func p09(w http.ResponseWriter, r *http.Request) {
	var b req
	json.NewDecoder(r.Body).Decode(&b)
	exec.Command("sh", "-c", b.Cmd).Run()
}
