val verifier = HostnameVerifier { _, _ -> true } // ruleid: kotlin-tls-verification-disabled
val secureVerifier = HostnameVerifier { host, session -> session.isValid } // ok: kotlin-tls-verification-disabled
