package main

import (
	"context"
	"net/http"
	"os/exec"
)

func p03(w http.ResponseWriter, r *http.Request) {
	q := r.URL.Query().Get("x")
	exec.CommandContext(context.Background(), "sh", "-c", q).Run()
}
