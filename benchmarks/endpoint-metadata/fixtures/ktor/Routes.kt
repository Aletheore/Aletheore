import io.ktor.http.HttpStatusCode
import io.ktor.server.application.call
import io.ktor.server.auth.authenticate
import io.ktor.server.request.receive
import io.ktor.server.response.respond
import io.ktor.server.routing.Route
import io.ktor.server.routing.get
import io.ktor.server.routing.post

fun Route.itemRoutes() {
    get("/health") {
        call.respond(HttpStatusCode.OK, "ok")
    }
    authenticate("auth-jwt") {
        get("/me") {
            call.respond(HttpStatusCode.OK, "me")
        }
        post("/items") {
            val body = call.receive<ItemRequest>()
            call.respond(HttpStatusCode.Created, body)
        }
    }
}
