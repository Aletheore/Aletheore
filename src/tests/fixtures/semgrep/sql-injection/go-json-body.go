package fixtures

import (
	"database/sql"
	"encoding/json"
	"net/http"

	"github.com/gin-gonic/gin"
)

type searchRequest struct {
	Name string `json:"name"`
}

func jsonBodySQL(r *http.Request, db *sql.DB) {
	var input searchRequest
	_ = json.NewDecoder(r.Body).Decode(&input)
	query := "SELECT * FROM accounts WHERE name = '" + input.Name + "'"
	// ruleid-next-line: sql-injection-go-hint
	db.Query(query)
}

func jsonBodyBoundSQL(r *http.Request, db *sql.DB) {
	var input searchRequest
	_ = json.NewDecoder(r.Body).Decode(&input)
	// ok: sql-injection-go-hint
	db.Query("SELECT * FROM accounts WHERE name = ?", input.Name)
}

func ginJSONBodySQL(c *gin.Context, db *sql.DB) {
	var input searchRequest
	_ = c.ShouldBindJSON(&input)
	query := "SELECT * FROM accounts WHERE name = '" + input.Name + "'"
	// ruleid-next-line: sql-injection-go-hint
	db.Query(query)
}

func ginJSONBodyBoundSQL(c *gin.Context, db *sql.DB) {
	var input searchRequest
	_ = c.BindJSON(&input)
	// ok: sql-injection-go-hint
	db.Query("SELECT * FROM accounts WHERE name = ?", input.Name)
}
