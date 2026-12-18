package example

import "os/exec"

func unbounded(command string) {
	_ = exec.Command(command) // ruleid: go-subprocess-no-timeout
}

func bounded(ctx context.Context, command string) {
	_ = exec.CommandContext(ctx, command) // ok: go-subprocess-no-timeout
}
