import org.springframework.http.*;
class S {
  Object f(Bag bag, jakarta.servlet.http.HttpServletResponse res) {
    res.addCookie(new Cookie("sid", "x"));  // effect: cookie sid
    bag.status(404);  // not an effect
    return ResponseEntity.status(404).build();  // effect: status 404
  }
}
