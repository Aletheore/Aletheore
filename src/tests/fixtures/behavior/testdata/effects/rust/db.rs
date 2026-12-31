use sqlx::PgPool;
async fn f(pool: &PgPool, album: Album) {
    sqlx::query("INSERT INTO orders (id) VALUES (1)").execute(pool).await;  // effect: write orders
    sqlx::query!("SELECT * FROM users").fetch_all(pool).await;  // effect: read users
    album.query("INSERT INTO orders");  // not an effect
}
