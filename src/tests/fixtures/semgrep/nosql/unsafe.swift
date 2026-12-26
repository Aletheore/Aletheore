import MongoSwift
import Vapor

func search(_ req: Request, _ collection: MongoCollection<BSONDocument>) async throws {
    let filter = try await req.content.decode(BSONDocument.self)
    try await collection.find(filter) // ruleid: swift-nosql-injection
}
