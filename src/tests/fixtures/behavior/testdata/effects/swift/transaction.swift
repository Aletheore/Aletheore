import GRDB
func f(q: DatabaseQueue, bank: Bank) throws {
  try q.inTransaction { db in return .commit }  // effect: begin
  bank.inTransaction { }  // not an effect
}
