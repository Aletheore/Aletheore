package main

import (
	"net/http"
	"os/exec"

	"github.com/go-chi/chi/v5"
)

func p08(w http.ResponseWriter, r *http.Request) {
	id := chi.URLParam(r, "id")
	exec.Command("sh", "-c", id).Run()
}
