struct Search { name: String }
struct RecordId { id: String }
struct Filter { category: String }

async fn axum_query(
    axum::extract::Query(params): axum::extract::Query<Search>,
    db: &sqlx::PgPool,
) {
    let sql = format!("SELECT * FROM accounts WHERE name = '{}'", params.name);
    // ruleid-next-line: sql-injection-rust-hint
    sqlx::query(&sql).execute(db).await;

    // ok: sql-injection-rust-hint
    sqlx::query("SELECT * FROM accounts WHERE name = $1").bind(params.name).execute(db).await;
}

async fn actix_path(
    actix_web::web::Path(record): actix_web::web::Path<RecordId>,
    db: &sqlx::PgPool,
) {
    let sql = format!("SELECT * FROM accounts WHERE id = {}", record.id);
    // ruleid-next-line: sql-injection-rust-hint
    sqlx::query(&sql).execute(db).await;

    // ok: sql-injection-rust-hint
    sqlx::query("SELECT * FROM accounts WHERE id = $1").bind(record.id).execute(db).await;
}

async fn axum_json(
    axum::Json(filter): axum::Json<Filter>,
    db: &sqlx::PgPool,
) {
    let sql = format!("SELECT * FROM accounts WHERE category = '{}'", filter.category);
    // ruleid-next-line: sql-injection-rust-hint
    sqlx::query(&sql).execute(db).await;

    // ok: sql-injection-rust-hint
    sqlx::query("SELECT * FROM accounts WHERE category = $1").bind(filter.category).execute(db).await;
}

async fn axum_form(
    axum::Form(filter): axum::Form<Filter>,
    db: &sqlx::PgPool,
) {
    let sql = format!("SELECT * FROM accounts WHERE category = '{}'", filter.category);
    // ruleid-next-line: sql-injection-rust-hint
    sqlx::query(&sql).execute(db).await;

    // ok: sql-injection-rust-hint
    sqlx::query("SELECT * FROM accounts WHERE category = $1").bind(filter.category).execute(db).await;
}

async fn actix_query(
    actix_web::web::Query(params): actix_web::web::Query<Search>,
    db: &sqlx::PgPool,
) {
    let sql = format!("SELECT * FROM accounts WHERE name = '{}'", params.name);
    // ruleid-next-line: sql-injection-rust-hint
    sqlx::query(&sql).execute(db).await;

    // ok: sql-injection-rust-hint
    sqlx::query("SELECT * FROM accounts WHERE name = $1").bind(params.name).execute(db).await;
}

async fn actix_json(
    actix_web::web::Json(filter): actix_web::web::Json<Filter>,
    db: &sqlx::PgPool,
) {
    let sql = format!("SELECT * FROM accounts WHERE category = '{}'", filter.category);
    // ruleid-next-line: sql-injection-rust-hint
    sqlx::query(&sql).execute(db).await;

    // ok: sql-injection-rust-hint
    sqlx::query("SELECT * FROM accounts WHERE category = $1").bind(filter.category).execute(db).await;
}

async fn actix_form(
    actix_web::web::Form(filter): actix_web::web::Form<Filter>,
    db: &sqlx::PgPool,
) {
    let sql = format!("SELECT * FROM accounts WHERE category = '{}'", filter.category);
    // ruleid-next-line: sql-injection-rust-hint
    sqlx::query(&sql).execute(db).await;

    // ok: sql-injection-rust-hint
    sqlx::query("SELECT * FROM accounts WHERE category = $1").bind(filter.category).execute(db).await;
}
