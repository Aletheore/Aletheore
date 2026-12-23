using Microsoft.EntityFrameworkCore;
class Db : DbContext { public DbSet<Order> Orders { get; set; } }
class S { Db db; Album album;
  async Task F(Order o) {
    db.Orders.Add(o);  // effect: write Orders
    await db.Orders.ToListAsync();  // effect: read Orders
    album.Orders.Add(o);  // not an effect
  }
}
