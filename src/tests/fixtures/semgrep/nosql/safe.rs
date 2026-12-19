use axum::Json;
use mongodb::{bson::{doc, Document}, Collection};

async fn search(Json(name): Json<String>, collection: Collection<Document>) {
    let filter = doc! { "name": name };
    collection.find(filter).await.unwrap(); // ok: rust-nosql-injection
}

async fn static_filter(collection: Collection<Document>) {
    collection.find(doc! { "active": true }).await.unwrap(); // ok: rust-nosql-injection
}
