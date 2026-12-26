use actix_web::HttpResponse;

fn render(req: actix_web::HttpRequest) -> actix_web::HttpResponse {
    let name = ammonia::clean(req.match_info().get("name").unwrap_or(""));
    HttpResponse::Ok().content_type("text/html").body(name) // ok: rust-xss-taint
}
