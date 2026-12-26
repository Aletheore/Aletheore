import MongoSwift
import Vapor

func search(_ req: Request, _ collection: MongoCollection<BSONDocument>) async throws {
    let name = try await req.content.decode(String.self)
    let filter: BSONDocument = ["name": .string(name)]
    try await collection.find(filter) // ok: swift-nosql-injection
}

func staticFilter(_ collection: MongoCollection<BSONDocument>) async throws {
    try await collection.find(["active": .bool(true)]) // ok: swift-nosql-injection
}
