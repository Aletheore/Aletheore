import Foundation
func f(door: Door) {
  door.exit(2)  // not an effect
  exit(2)  // effect: exit 2
}
