import org.springframework.web.client.RestTemplate;
class S { RestTemplate rest = new RestTemplate(); Queue q;
  void f() {
    rest.postForObject("https://x.io/pay", null, String.class);  // effect: POST /pay
    q.postForObject("x");  // not an effect
  }
}
