package handlers

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/exec"
	"strconv"

	"github.com/go-chi/chi/v5"
	"github.com/gorilla/mux"
)

func unsafeQuerySh(w http.ResponseWriter, r *http.Request) {
	cmd := r.URL.Query().Get("cmd")
	// ruleid: go-exec-shell-c-request
	_ = exec.Command("sh", "-c", cmd).Run()
}

func unsafeFormValueBash(w http.ResponseWriter, r *http.Request) {
	target := r.FormValue("host")
	// ruleid: go-exec-shell-c-request
	_ = exec.Command("bash", "-c", "ping -c 1 "+target).Run()
}

func unsafePostFormValueCommandContext(w http.ResponseWriter, r *http.Request) {
	arg := r.PostFormValue("script")
	// ruleid: go-exec-shell-c-request
	_ = exec.CommandContext(r.Context(), "sh", "-c", arg).Run()
}

func unsafeHeaderGet(w http.ResponseWriter, r *http.Request) {
	tool := r.Header.Get("X-Tool")
	// ruleid: go-exec-shell-c-request
	_ = exec.Command("/bin/bash", "-c", fmt.Sprintf("which %s", tool)).Run()
}

func unsafeBodyReadAll(w http.ResponseWriter, r *http.Request) {
	body, err := io.ReadAll(r.Body)
	if err != nil {
		return
	}
	// ruleid: go-exec-shell-c-request
	_ = exec.Command("sh", "-c", string(body)).Run()
}

func unsafeBodyJsonDecode(w http.ResponseWriter, r *http.Request) {
	var payload struct {
		Cmd string `json:"cmd"`
	}
	if err := json.NewDecoder(r.Body).Decode(&payload); err != nil {
		return
	}
	// ruleid: go-exec-shell-c-request
	_ = exec.Command("bash", "-c", payload.Cmd).Run()
}

func unsafeBodyIoCopy(w http.ResponseWriter, r *http.Request) {
	var buf bytes.Buffer
	_, _ = io.Copy(&buf, r.Body)
	// ruleid: go-exec-shell-c-request
	_ = exec.CommandContext(context.Background(), "/bin/sh", "-ec", buf.String()).Run()
}

func unsafeOptionBeforeFlag(w http.ResponseWriter, r *http.Request) {
	name := chi.URLParam(r, "name")
	// ruleid: go-exec-shell-c-request
	_ = exec.Command("sh", "-e", "-c", "echo "+name).Run()
}

func unsafeMuxVarsTrailingArg(w http.ResponseWriter, r *http.Request) {
	id := mux.Vars(r)["id"]
	// ruleid: go-exec-shell-c-request
	_ = exec.Command("/usr/bin/sh", "-c", "ls "+id, "_").Run()
}

func unsafeRawStringShellAndFlag(w http.ResponseWriter, r *http.Request) {
	q := r.URL.Query()
	// ruleid: go-exec-shell-c-request
	_ = exec.Command(`bash`, `-c`, q.Get("run")).Run()
}

func unsafeScannerAndConstantShell(w http.ResponseWriter, r *http.Request) {
	scanner := bufio.NewScanner(r.Body)
	if scanner.Scan() {
		shell := "sh"
		// ruleid: go-exec-shell-c-request
		_ = exec.Command(shell, "-c", "--", scanner.Text()).Run()
	}
}

func unsafeCombinedClAndUrlFields(w http.ResponseWriter, r *http.Request) {
	// ruleid: go-exec-shell-c-request
	_ = exec.Command("bash", "-cl", r.FormValue("x")).Run()
	// ruleid: go-exec-shell-c-request
	_ = exec.Command("sh", "-c", "ls "+r.URL.Path).Run()
	// ruleid: go-exec-shell-c-request
	_ = exec.Command("sh", "-c", r.URL.RawQuery).Run()
}

func safeLiteralCommands(w http.ResponseWriter, r *http.Request) {
	// ok: go-exec-shell-c-request
	_ = exec.Command("sh", "-c", "ls -la /tmp").Run()
	// ok: go-exec-shell-c-request
	_ = exec.Command("bash", "-c", "echo hello").Run()
	// ok: go-exec-shell-c-request
	_ = exec.CommandContext(r.Context(), "sh", "-c", "date").Run()
}

func safeLiteralScriptWithPositionalArg(w http.ResponseWriter, r *http.Request) {
	user := r.URL.Query().Get("user")
	// ok: go-exec-shell-c-request
	_ = exec.Command("sh", "-c", `echo "hello $1"`, "sh", user).Run()
}

func safeDirectBinaryArgs(w http.ResponseWriter, r *http.Request) {
	dir := r.URL.Query().Get("dir")
	// ok: go-exec-shell-c-request
	_ = exec.Command("ls", "-la", dir).Run()
	// ok: go-exec-shell-c-request
	_ = exec.CommandContext(r.Context(), "grep", "-n", r.FormValue("pat"), "/var/log/app.log").Run()
}

func safeParsedNumber(w http.ResponseWriter, r *http.Request) {
	n, err := strconv.Atoi(r.URL.Query().Get("count"))
	if err != nil {
		return
	}
	// ok: go-exec-shell-c-request
	_ = exec.Command("sh", "-c", fmt.Sprintf("seq 1 %d", n)).Run()
}

func safeNonRequestSource(w http.ResponseWriter, r *http.Request) {
	host, _ := os.Hostname()
	// ok: go-exec-shell-c-request
	_ = exec.Command("sh", "-c", "echo "+host).Run()
}

type fakeRunner struct{}

func (fakeRunner) Command(name string, args ...string) {}

func safeNonExecPackage(w http.ResponseWriter, r *http.Request) {
	custom := fakeRunner{}
	// ok: go-exec-shell-c-request
	custom.Command("sh", "-c", r.URL.Query().Get("cmd"))
}
