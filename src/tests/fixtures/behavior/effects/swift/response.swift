import Vapor
func f(req: Request, bag: Bag) throws -> Response {
  bag.status(404)  // not an effect
  if req.isOld { return req.redirect(to: "/login") }  // effect: redirect /login
  return Response(status: .notFound)  // effect: status 404
}
