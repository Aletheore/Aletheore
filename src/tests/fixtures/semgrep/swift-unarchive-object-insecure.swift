import Foundation

func loadUnsafeFromData(_ data: Data) -> Any? {
    // ruleid: swift-unarchive-object-insecure
    return NSKeyedUnarchiver.unarchiveObject(with: data)
}

func loadUnsafeFromFile(_ path: String) -> Any? {
    // ruleid: swift-unarchive-object-insecure
    return NSKeyedUnarchiver.unarchiveObject(withFile: path)
}

func loadUnsafeQualified(_ data: Data) -> Any? {
    // ruleid: swift-unarchive-object-insecure
    return Foundation.NSKeyedUnarchiver.unarchiveObject(with: data)
}

func loadSafeSecureCoding(_ data: Data) throws -> NSString? {
    // ok: swift-unarchive-object-insecure
    return try NSKeyedUnarchiver.unarchivedObject(ofClass: NSString.self, from: data)
}

func loadSafeTopLevel(_ data: Data) throws -> Any? {
    // ok: swift-unarchive-object-insecure
    return try NSKeyedUnarchiver.unarchiveTopLevelObjectWithData(data)
}
