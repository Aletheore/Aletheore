use mongodb::{bson::Document, Collection};

async fn search(axum::Json(filter): axum::Json<bson::Document>, collection: Collection<Document>) {
    collection.find(filter).await.unwrap(); // ruleid: rust-nosql-injection
}

async fn find_one(
    actix_web::web::Json(filter): actix_web::web::Json<bson::Document>,
    collection: Collection<Document>,
) {
    collection.find_one(filter).await.unwrap(); // ruleid: rust-nosql-injection
}

async fn aggregate(
    actix_web::web::Json(pipeline): actix_web::web::Json<Vec<bson::Document>>,
    collection: Collection<Document>,
) {
    collection.aggregate(pipeline).await.unwrap(); // ruleid: rust-nosql-injection
}

async fn update(
    axum::Json(filter): axum::Json<bson::Document>,
    collection: Collection<Document>,
) {
    collection.update_one(filter, bson::doc! { "$set": { "active": true } }) // ruleid: rust-nosql-injection
        .await.unwrap();
}

async fn delete(
    actix_web::web::Json(filter): actix_web::web::Json<bson::Document>,
    collection: Collection<Document>,
) {
    collection.delete_one(filter).await.unwrap(); // ruleid: rust-nosql-injection
}
