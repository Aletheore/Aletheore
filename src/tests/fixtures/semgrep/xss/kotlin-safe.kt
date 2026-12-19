import io.ktor.http.ContentType
import io.ktor.server.application.ApplicationCall
import org.owasp.encoder.Encode

suspend fun render(call: ApplicationCall) {
    val name = Encode.forHtml(call.request.queryParameters["name"] ?: "")
    call.respondText("<p>$name</p>", ContentType.Text.Html) // ok: kotlin-xss-taint
}
