use actix_web::dev::{ServiceRequest, ServiceResponse};
use actix_web::http::header::{HeaderName, HeaderValue};
use actix_web::middleware::{from_fn, Next};
use actix_web::{web, App, Error, HttpResponse, HttpServer};
use opentelemetry::global;
use opentelemetry_instrumentation_actix_web::RequestTracing;
use opentelemetry_otlp::{Protocol, SpanExporter, WithExportConfig};
use opentelemetry_sdk::{propagation::TraceContextPropagator, trace::SdkTracerProvider, Resource};
use serde_json::json;

async fn index() -> HttpResponse { HttpResponse::Ok().json(json!({"ok": true})) }
async fn health() -> HttpResponse { HttpResponse::Ok().json(json!({"ok": true})) }
async fn me() -> HttpResponse { HttpResponse::Ok().json(json!({"me": true})) }
async fn get_user(id: web::Path<u64>) -> HttpResponse { HttpResponse::Ok().json(json!({"id": id.into_inner()})) }
async fn user_post(p: web::Path<(String, String)>) -> HttpResponse {
    let (id, pid) = p.into_inner();
    HttpResponse::Ok().json(json!({"user": id, "post": pid}))
}
async fn get_file(name: web::Path<String>) -> HttpResponse { HttpResponse::Ok().json(json!({"name": name.into_inner()})) }
async fn create_order() -> HttpResponse { HttpResponse::Created().json(json!({"created": true})) }
async fn list_items() -> HttpResponse { HttpResponse::Ok().json(json!({"items": []})) }
async fn get_item(id: web::Path<u64>) -> HttpResponse { HttpResponse::Ok().json(json!({"id": id.into_inner()})) }

// Ground truth: the pattern Actix's own router matched, read after dispatch. A 405 matched a resource but ran no handler; a 404 from
// a rejected `Path<u64>` or a handler's own not-found is indistinguishable from the outside, so a matched pattern counts.
async fn stamp(req: ServiceRequest, next: Next<impl actix_web::body::MessageBody>) -> Result<ServiceResponse<impl actix_web::body::MessageBody>, Error> {
    let mut res = next.call(req).await?;
    let status = res.status().as_u16();
    if status != 405 {
        if let Some(pattern) = res.request().match_pattern() {
            let name = res.request().match_name().unwrap_or("handler").to_string();
            let h = res.headers_mut();
            h.insert(HeaderName::from_static("x-truth-route"), HeaderValue::from_str(&pattern).unwrap());
            h.insert(HeaderName::from_static("x-truth-handler"), HeaderValue::from_str(&name).unwrap());
            h.insert(HeaderName::from_static("x-truth-file"), HeaderValue::from_static("src/main.rs"));
        }
    }
    Ok(res)
}

#[actix_web::main]
async fn main() -> std::io::Result<()> {
    let port: u16 = std::env::args().nth(1).unwrap().parse().unwrap();
    let endpoint = format!("{}/v1/traces", std::env::var("OTEL_COLLECTOR").unwrap());
    let exporter = SpanExporter::builder().with_http().with_protocol(Protocol::HttpJson).with_endpoint(endpoint).build().unwrap();
    let provider = SdkTracerProvider::builder()
        .with_batch_exporter(exporter)
        .with_resource(Resource::builder().with_service_name("otel-map-actix").build())
        .build();
    global::set_tracer_provider(provider.clone());
    global::set_text_map_propagator(TraceContextPropagator::new());

    let server = HttpServer::new(|| {
        App::new()
            .wrap(from_fn(stamp))
            .wrap(RequestTracing::new())
            .service(web::resource("/").name("index").route(web::get().to(index)))
            .service(web::resource("/health").name("health").route(web::get().to(health)))
            .service(web::resource("/users/me").name("me").route(web::get().to(me)))
            .service(web::resource("/users/{id}").name("get_user").guard(actix_web::guard::Get()).to(get_user))
            .service(
                web::resource("/users/{id}/posts/{pid}")
                    .name("user_post")
                    .route(web::get().to(user_post))
                    .route(web::delete().to(user_post)),
            )
            .service(web::resource("/files/{name:.*}").name("get_file").route(web::get().to(get_file)))
            .service(web::resource("/orders").name("create_order").route(web::post().to(create_order)))
            .service(
                web::scope("/api/v1")
                    .service(web::resource("/items").name("list_items").route(web::get().to(list_items)))
                    .service(web::resource("/items/{id}").name("get_item").route(web::get().to(get_item))),
            )
    })
    .bind(("127.0.0.1", port))?
    .run();
    let result = server.await;
    let _ = provider.shutdown();
    result
}
