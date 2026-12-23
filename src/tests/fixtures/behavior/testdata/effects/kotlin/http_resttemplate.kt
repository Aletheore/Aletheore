import org.springframework.web.client.RestTemplate
class S {
  val rest = RestTemplate()
  fun f() {
    rest.getForObject("https://x.io/pay", String::class.java)  // effect: GET /pay
  }
}
