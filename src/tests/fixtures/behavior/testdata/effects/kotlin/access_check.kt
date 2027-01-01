import io.ktor.server.auth.*
fun Route.r() {
  authenticate("jwt") {  // effect: login jwt
    get("/a") { }
  }
  decorate("jwt") { }  // not an effect
}
