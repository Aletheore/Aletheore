import Vapor
extension In: Validatable {
  static func validations(_ v: inout Validations) {
    v.add("amount", as: Int.self, is: .range(1...10))  // effect: range amount
    bag.add("amount")  // not an effect
  }
}
