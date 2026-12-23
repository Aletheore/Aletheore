using Microsoft.AspNetCore.Mvc;
class S : ControllerBase { Bag bag;
  IActionResult F(bool a) {
    Response.Cookies.Append("sid", "x");  // effect: cookie sid
    bag.NotFound();  // not an effect
    if (a) return Redirect("/login");  // effect: redirect /login
    return NotFound();  // effect: status 404
  }
}
