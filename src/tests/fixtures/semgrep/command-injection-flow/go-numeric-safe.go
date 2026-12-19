package fixtures

import (
	"fmt"
	"net/http"
	"os/exec"
	"strconv"

	"github.com/gin-gonic/gin"
)

func numericParsedCommand(r *http.Request) {
	count, _ := strconv.Atoi(r.URL.Query().Get("count"))
	command := fmt.Sprintf("echo %d", count)
	// ok: command-injection-go-hint
	exec.Command("sh", "-c", command).Run()
}

func numericStringCommand(r *http.Request) {
	count, _ := strconv.Atoi(r.URL.Query().Get("count"))
	command := "echo " + strconv.Itoa(count)
	// ok: command-injection-go-hint
	exec.Command("bash", "-c", command).Run()
}

func ginParseIntCommand(c *gin.Context) {
	count, _ := strconv.ParseInt(c.Query("count"), 10, 64)
	command := fmt.Sprintf("echo %d", count)
	// ok: command-injection-go-hint
	exec.Command("sh", "-c", command).Run()
}
