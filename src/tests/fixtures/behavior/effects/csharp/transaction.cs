using Microsoft.EntityFrameworkCore;
class S { DbContext db; Bank bank;
  void F() {
    using var t = db.Database.BeginTransaction();  // effect: begin
    bank.BeginTransaction();  // not an effect
  }
}
