using Microsoft.AspNetCore.Authorization;
[Authorize(Roles = "Admin")]  // effect: role Admin
class S {
  [EnableCors("all")]  // effect: cors all
  public void F() {}
  [Obsolete("Admin")]  // not an effect
  public void G() {}
}
