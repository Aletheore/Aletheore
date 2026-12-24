import org.springframework.web.client.RestTemplate
class S(val rest: RestTemplate, val q: Queue) {
  fun f() {
    rest.postForObject("https://x.io/pay", null, String::class.java)  // effect: POST /pay
    q.postForObject("x")  // not an effect
  }
}
