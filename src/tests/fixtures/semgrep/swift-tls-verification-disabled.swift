import Foundation

func acceptServerTrust(_ trust: SecTrust, completionHandler: (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
    completionHandler(.useCredential, URLCredential(trust: trust)) // ruleid: swift-tls-verification-disabled
}
