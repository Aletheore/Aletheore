import Foundation
func f(race: Race) async throws {
  Task { await g() }  // effect: spawn g
  try await Task.sleep(nanoseconds: 500)  // effect: sleep 500
  race.sleep(500)  // not an effect
}
