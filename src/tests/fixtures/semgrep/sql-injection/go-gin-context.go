package fixtures

import (
	"database/sql"
	"fmt"
	"strconv"

	"github.com/gin-gonic/gin"
)

func ginQuery(c *gin.Context, db *sql.DB) {
	query := "SELECT * FROM accounts WHERE name = '" + c.Query("name") + "'"
	// ruleid-next-line: sql-injection-go-hint
	db.Query(query)
	// ok: sql-injection-go-hint
	db.Query("SELECT * FROM accounts WHERE name = ?", c.Query("name"))
}

func ginDefaultQuery(c *gin.Context, db *sql.DB) {
	query := fmt.Sprintf("SELECT * FROM accounts WHERE id = %s", c.DefaultQuery("id", "0"))
	// ruleid-next-line: sql-injection-go-hint
	db.Query(query)
}

func ginPathParam(c *gin.Context, db *sql.DB) {
	query := "SELECT * FROM accounts WHERE id = " + c.Param("id")
	// ruleid-next-line: sql-injection-go-hint
	db.Query(query)
}

func ginPostForm(c *gin.Context, db *sql.DB) {
	query := "SELECT * FROM accounts WHERE name = '" + c.PostForm("name") + "'"
	// ruleid-next-line: sql-injection-go-hint
	db.Query(query)
}

func ginGetPostForm(c *gin.Context, db *sql.DB) {
	name, _ := c.GetPostForm("name")
	query := "SELECT * FROM accounts WHERE name = '" + name + "'"
	// ruleid-next-line: sql-injection-go-hint
	db.Query(query)
}

func ginNumericQuery(c *gin.Context, db *sql.DB) {
	id, _ := strconv.Atoi(c.Query("id"))
	query := fmt.Sprintf("SELECT * FROM accounts WHERE id = %d", id)
	// ok: sql-injection-go-hint
	db.Query(query)
	query = "SELECT * FROM accounts WHERE id = " + strconv.Itoa(id)
	// ok: sql-injection-go-hint
	db.Query(query)
}

func ginParseIntQuery(c *gin.Context, db *sql.DB) {
	id, _ := strconv.ParseInt(c.Param("id"), 10, 64)
	query := fmt.Sprintf("SELECT * FROM accounts WHERE id = %d", id)
	// ok: sql-injection-go-hint
	db.Query(query)
}

type accountHandler struct{}

func (*accountHandler) ginReceiverSafeQuery(c *gin.Context, db *sql.DB) {
	id, _ := strconv.Atoi(c.Query("id"))
	query := fmt.Sprintf("SELECT * FROM accounts WHERE id = %d", id)
	// ok: sql-injection-go-hint
	db.Query(query)
}

func registerGinRoutes(router *gin.Engine, db *sql.DB) {
	router.GET("/search", func(c *gin.Context) {
		query := "SELECT * FROM accounts WHERE name = '" + c.Query("name") + "'"
		// ruleid-next-line: sql-injection-go-hint
		db.Query(query)
	})
	router.GET("/account", func(c *gin.Context) {
		id, _ := strconv.Atoi(c.Param("id"))
		query := fmt.Sprintf("SELECT * FROM accounts WHERE id = %d", id)
		// ok: sql-injection-go-hint
		db.Query(query)
	})
}
