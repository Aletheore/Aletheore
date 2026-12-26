import Alamofire
func f(q: Queue) {
  AF.request("https://x.io/pay", method: .post)  // effect: POST /pay
  q.request("x", method: .post)  // not an effect
}
