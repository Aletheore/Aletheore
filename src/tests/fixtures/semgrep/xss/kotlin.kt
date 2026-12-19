import io.ktor.http.ContentType
import io.ktor.server.application.ApplicationCall

suspend fun render(call: ApplicationCall) {
    val name = call.request.queryParameters["name"] ?: ""
    call.respondText("<p>$name</p>", ContentType.Text.Html) // ruleid: kotlin-xss-taint
}
