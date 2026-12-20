import io.ktor.http.ContentType
import io.ktor.server.application.ApplicationCall

suspend fun render(call: ApplicationCall) {
    val name = call.request.queryParameters["name"] ?: ""
    call.respondText("<p>$name</p>", ContentType.Text.Html) // ruleid: kotlin-xss-taint
}

suspend fun renderBody(call: ApplicationCall) {
    val body = call.receiveText()
    call.respondText("<p>$body</p>", ContentType.Text.Html) // ruleid: kotlin-xss-taint
}

suspend fun renderForm(call: ApplicationCall) {
    val name = call.receiveParameters()["name"] ?: ""
    call.respondText("<p>$name</p>", ContentType.Text.Html) // ruleid: kotlin-xss-taint
}
