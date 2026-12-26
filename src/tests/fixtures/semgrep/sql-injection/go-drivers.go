package fixtures

import (
	"context"
	"database/sql"
	"fmt"
	"net/http"
)

func pgxPoolQuery(r *http.Request, pool *pgxpool.Pool) {
	name := r.URL.Query().Get("name")
	query := fmt.Sprintf("SELECT * FROM accounts WHERE name = '%s'", name)
	// ruleid-next-line: sql-injection-go-hint
	pool.Query(context.Background(), query)

	// ok: sql-injection-go-hint
	pool.Query(context.Background(), "SELECT * FROM accounts WHERE name = $1", name)
}

func sqlxQuery(r *http.Request, db *sqlx.DB) {
	name := r.URL.Query().Get("name")
	query := "SELECT * FROM accounts WHERE name = '" + name + "'"
	// ruleid-next-line: sql-injection-go-hint
	db.Queryx(query)

	// ok: sql-injection-go-hint
	db.Queryx("SELECT * FROM accounts WHERE name = ?", name)
}

func gormRaw(r *http.Request, db *gorm.DB) {
	name := r.URL.Query().Get("name")
	query := fmt.Sprintf("SELECT * FROM accounts WHERE name = '%s'", name)
	var rows []Account
	// ruleid-next-line: sql-injection-go-hint
	db.Raw(query).Scan(&rows)

	// ok: sql-injection-go-hint
	db.Raw("SELECT * FROM accounts WHERE name = ?", name).Scan(&rows)
}

func goRequestValueSources(r *http.Request, db *sql.DB) {
	name := r.PathValue("name")
	query := fmt.Sprintf("SELECT * FROM accounts WHERE name = '%s'", name)
	// ruleid-next-line: sql-injection-go-hint
	db.Query(query)

	name = r.URL.Query()["name"][0]
	query = "SELECT * FROM accounts WHERE name = '" + name + "'"
	// ruleid-next-line: sql-injection-go-hint
	db.Query(query)

	name = r.Form["name"][0]
	query = "SELECT * FROM accounts WHERE name = '" + name + "'"
	// ruleid-next-line: sql-injection-go-hint
	db.Query(query)

	name = r.PostForm["name"][0]
	query = "SELECT * FROM accounts WHERE name = '" + name + "'"
	// ruleid-next-line: sql-injection-go-hint
	db.Query(query)

	// ok: sql-injection-go-hint
	db.Query("SELECT * FROM accounts WHERE name = ?", r.PathValue("name"))
}
