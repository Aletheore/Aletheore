use sqlx::PgPool;
async fn f(pool: &PgPool, bank: Bank) {
    let tx = pool.begin().await;  // effect: begin
    bank.begin();  // not an effect
}
