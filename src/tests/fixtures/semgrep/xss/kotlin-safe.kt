import io.ktor.http.ContentType
import io.ktor.server.application.ApplicationCall
import org.owasp.encoder.Encode

suspend fun render(call: ApplicationCall) {
    val name = Encode.forHtml(call.request.queryParameters["name"] ?: "")
    call.respondText("<p>$name</p>", ContentType.Text.Html) // ok: kotlin-xss-taint
}

suspend fun renderBody(call: ApplicationCall) {
    val body = Encode.forHtml(call.receiveText())
    call.respondText("<p>$body</p>", ContentType.Text.Html) // ok: kotlin-xss-taint
}

suspend fun renderForm(call: ApplicationCall) {
    val name = Encode.forHtml(call.receiveParameters()["name"] ?: "")
    call.respondText("<p>$name</p>", ContentType.Text.Html) // ok: kotlin-xss-taint
}
