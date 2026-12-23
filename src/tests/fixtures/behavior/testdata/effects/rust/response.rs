use actix_web::HttpResponse;
async fn f(a: bool, bag: Bag) -> HttpResponse {
    bag.finish(404);  // not an effect
    if a { return HttpResponse::NotFound().finish(); }  // effect: status 404
    HttpResponse::Found().insert_header(("Location", "/login")).finish()  // effect: redirect /login
}
