use axum::extract::Query;
use axum::Json;
use actix_web::web;

struct Search { name: String }
struct Filter { category: String }

async fn axum_query(Query(params): Query<Search>, db: &sqlx::PgPool) {
    let sql = format!("SELECT * FROM accounts WHERE name = '{}'", params.name);
    // ruleid-next-line: sql-injection-rust-hint
    sqlx::query(&sql).execute(db).await;

    // ok: sql-injection-rust-hint
    sqlx::query("SELECT * FROM accounts WHERE name = $1").bind(params.name).execute(db).await;
}

async fn axum_json(Json(filter): Json<Filter>, db: &sqlx::PgPool) {
    let sql = format!("SELECT * FROM accounts WHERE category = '{}'", filter.category);
    // ruleid-next-line: sql-injection-rust-hint
    sqlx::query(&sql).execute(db).await;

    // ok: sql-injection-rust-hint
    sqlx::query("SELECT * FROM accounts WHERE category = $1").bind(filter.category).execute(db).await;
}

async fn actix_query(web::Query(params): web::Query<Search>, db: &sqlx::PgPool) {
    let sql = format!("SELECT * FROM accounts WHERE name = '{}'", params.name);
    // ruleid-next-line: sql-injection-rust-hint
    sqlx::query(&sql).execute(db).await;

    // ok: sql-injection-rust-hint
    sqlx::query("SELECT * FROM accounts WHERE name = $1").bind(params.name).execute(db).await;
}

async fn actix_json(web::Json(filter): web::Json<Filter>, db: &sqlx::PgPool) {
    let sql = format!("SELECT * FROM accounts WHERE category = '{}'", filter.category);
    // ruleid-next-line: sql-injection-rust-hint
    sqlx::query(&sql).execute(db).await;

    // ok: sql-injection-rust-hint
    sqlx::query("SELECT * FROM accounts WHERE category = $1").bind(filter.category).execute(db).await;
}
