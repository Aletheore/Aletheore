import org.jetbrains.exposed.sql.transactions.transaction
fun f(bank: Bank) {
  transaction { go() }  // effect: begin
  bank.transaction { go() }  // not an effect
}
