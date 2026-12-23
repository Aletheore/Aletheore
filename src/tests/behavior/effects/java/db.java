import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.jdbc.core.JdbcTemplate;
interface OrderRepository extends JpaRepository<Order, Long> {}
class S { OrderRepository orders; JdbcTemplate jdbc; Album album;
  void f(Order o) {
    orders.save(o);  // effect: write orders
    jdbc.update("DELETE FROM carts WHERE id = 1");  // effect: delete carts
    album.save(o);  // not an effect
  }
}
