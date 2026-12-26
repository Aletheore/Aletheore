async fn read_all(payload: Payload) -> Result<Bytes, Error> {
    let body = actix_web::body::to_bytes(payload).await?; // ruleid: unbounded-request-stream-read
    Ok(body)
}

async fn read_chunk(payload: Payload) -> Result<Option<Bytes>, Error> {
    payload.try_next().await // ok: unbounded-request-stream-read
}
