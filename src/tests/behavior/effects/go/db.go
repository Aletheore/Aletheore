package a

import ("database/sql"; "gorm.io/gorm")
func f(db *sql.DB, g *gorm.DB, album Album) {
	db.Exec("INSERT INTO orders (id) VALUES (1)")  // effect: write orders
	g.Delete(&Cart{}, 1)  // effect: delete carts
	album.Exec("INSERT INTO orders")  // not an effect
}
