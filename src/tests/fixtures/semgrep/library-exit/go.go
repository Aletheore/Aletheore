package sample
import "os"
func helper(code int) { os.Exit(code) } // ruleid: go-exit-in-library-function
func main() { os.Exit(0) }
