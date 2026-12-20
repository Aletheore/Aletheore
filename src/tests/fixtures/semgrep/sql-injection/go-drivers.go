package fixtures

import (
	"context"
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
