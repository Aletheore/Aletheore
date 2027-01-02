package a

import "database/sql"
func f(db *sql.DB, bank Bank) {
	tx, _ := db.Begin()  // effect: begin
	bank.Begin()  // not an effect
	tx.Commit()
}
