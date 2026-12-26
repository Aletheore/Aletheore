import javax.net.ssl.HostnameVerifier;
import org.apache.http.conn.ssl.NoopHostnameVerifier;
import org.apache.http.conn.ssl.TrustAllStrategy;
import org.apache.http.conn.ssl.TrustStrategy;

class InsecureHostnameVerifier {
    HostnameVerifier verifier = new HostnameVerifier() { // ruleid: java-tls-verification-disabled
        public boolean verify(String host, javax.net.ssl.SSLSession session) {
            return true;
        }
    };

    HostnameVerifier safeVerifier = HttpsURLConnection.getDefaultHostnameVerifier(); // ok: java-tls-verification-disabled
}


class ApacheTlsVerification {
    Object noOpSingleton = NoopHostnameVerifier.INSTANCE; // ruleid: java-tls-verification-disabled
    Object noOpConstructor = new NoopHostnameVerifier(); // ruleid: java-tls-verification-disabled
    Object qualifiedNoOp = org.apache.hc.client5.http.ssl.NoopHostnameVerifier.INSTANCE; // ruleid: java-tls-verification-disabled
    Object trustAllSingleton = TrustAllStrategy.INSTANCE; // ruleid: java-tls-verification-disabled
    Object qualifiedTrustAll = org.apache.http.conn.ssl.TrustAllStrategy.INSTANCE; // ruleid: java-tls-verification-disabled
    Object oldAllowAll = new org.apache.http.conn.ssl.AllowAllHostnameVerifier(); // ruleid: java-tls-verification-disabled

    TrustStrategy trustAll = new TrustStrategy() { // ruleid: java-tls-verification-disabled
        public boolean isTrusted(java.security.cert.X509Certificate[] chain, String authType) {
            return true;
        }
    };

    TrustStrategy validatesPresentChain = new TrustStrategy() { // ok: java-tls-verification-disabled
        public boolean isTrusted(java.security.cert.X509Certificate[] chain, String authType) {
            return chain != null && chain.length > 0;
        }
    };
}


class ApacheTlsLambdaVerification {
    Object oldClient = SSLContextBuilder.create().loadTrustMaterial(null, (chain, authType) -> true).build(); // ruleid: java-tls-verification-disabled
    Object newClient = org.apache.hc.core5.ssl.SSLContextBuilder.create().loadTrustMaterial(null, (chain, authType) -> true).build(); // ruleid: java-tls-verification-disabled
    Object strictClient = SSLContextBuilder.create().loadTrustMaterial(null, (chain, authType) -> chain != null && chain.length > 0).build(); // ok: java-tls-verification-disabled
}
