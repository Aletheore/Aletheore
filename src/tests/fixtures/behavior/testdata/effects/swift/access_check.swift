import Vapor
func f(app: RoutesBuilder, user: User, doc: Doc) throws {
  let api = app.grouped(User.guardMiddleware())  // effect: login
  guard user.isAdmin else { throw Abort(.forbidden) }  // effect: role isAdmin
  guard !doc.isEmpty else { return }  // not an effect
}
