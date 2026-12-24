import io.ktor.http.*
import io.ktor.server.response.*
suspend fun f(call: ApplicationCall, bag: Bag) {
  call.respond(HttpStatusCode.NotFound)  // effect: status 404
  call.respondRedirect("/login")  // effect: redirect /login
  bag.respond(1)  // not an effect
}
