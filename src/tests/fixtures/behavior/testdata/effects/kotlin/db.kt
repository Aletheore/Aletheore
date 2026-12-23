import org.jetbrains.exposed.sql.*
object Orders : Table("orders")
fun f(album: Album) {
  Orders.insert { it[id] = 1 }  // effect: write orders
  Orders.selectAll()  // effect: read orders
  album.insert { }  // not an effect
}
