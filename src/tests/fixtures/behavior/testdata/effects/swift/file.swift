import Foundation
func f(shop: Shop) throws {
  try "x".write(toFile: "/data/a.txt", atomically: true, encoding: .utf8)  // effect: write /data/a.txt
  try FileManager.default.removeItem(atPath: "/data/a.txt")  // effect: delete /data/a.txt
  shop.removeItem(atPath: "a")  // not an effect
}
