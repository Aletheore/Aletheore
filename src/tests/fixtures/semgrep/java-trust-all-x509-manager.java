import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import javax.net.ssl.X509TrustManager;

class TrustManagers {
    X509TrustManager unsafe = new X509TrustManager() {
        public void checkClientTrusted(X509Certificate[] chain, String authType) { }
        public void checkServerTrusted(X509Certificate[] chain, String authType) { } // ruleid: java-trust-all-x509-manager
        public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
    };

    X509TrustManager failClosed = new X509TrustManager() {
        public void checkClientTrusted(X509Certificate[] chain, String authType) throws CertificateException { throw new CertificateException(); }
        public void checkServerTrusted(X509Certificate[] chain, String authType) throws CertificateException { throw new CertificateException(); } // ok: java-trust-all-x509-manager
        public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
    };
}

class QualifiedTrustManager {
    javax.net.ssl.X509TrustManager unsafe = new javax.net.ssl.X509TrustManager() {
        public void checkClientTrusted(X509Certificate[] chain, String authType) { }
        public void checkServerTrusted(X509Certificate[] chain, String authType) { } // ruleid: java-trust-all-x509-manager
        public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
    };
}

class UnrelatedHelper {
    void checkServerTrusted() { } // ok: java-trust-all-x509-manager
}
