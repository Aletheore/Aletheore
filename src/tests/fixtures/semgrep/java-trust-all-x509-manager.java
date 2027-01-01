import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import javax.net.ssl.X509TrustManager;
import java.net.Socket;
import javax.net.ssl.SSLEngine;
import javax.net.ssl.X509ExtendedTrustManager;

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

class ExtendedTrustManagers {
    X509ExtendedTrustManager unsafe = new X509ExtendedTrustManager() {
        public void checkClientTrusted(X509Certificate[] chain, String authType, Socket socket) { }
        public void checkServerTrusted(X509Certificate[] chain, String authType, Socket socket) { } // ruleid: java-trust-all-x509-manager
        public void checkClientTrusted(X509Certificate[] chain, String authType, SSLEngine engine) { }
        public void checkServerTrusted(X509Certificate[] chain, String authType, SSLEngine engine) { } // ruleid: java-trust-all-x509-manager
        public void checkClientTrusted(X509Certificate[] chain, String authType) { }
        public void checkServerTrusted(X509Certificate[] chain, String authType) { } // ruleid: java-trust-all-x509-manager
        public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
    };

    X509ExtendedTrustManager failClosed = new X509ExtendedTrustManager() {
        public void checkClientTrusted(X509Certificate[] chain, String authType, Socket socket) throws CertificateException { throw new CertificateException(); }
        public void checkServerTrusted(X509Certificate[] chain, String authType, Socket socket) throws CertificateException { throw new CertificateException(); } // ok: java-trust-all-x509-manager
        public void checkClientTrusted(X509Certificate[] chain, String authType, SSLEngine engine) throws CertificateException { throw new CertificateException(); }
        public void checkServerTrusted(X509Certificate[] chain, String authType, SSLEngine engine) throws CertificateException { throw new CertificateException(); } // ok: java-trust-all-x509-manager
        public void checkClientTrusted(X509Certificate[] chain, String authType) throws CertificateException { throw new CertificateException(); }
        public void checkServerTrusted(X509Certificate[] chain, String authType) throws CertificateException { throw new CertificateException(); } // ok: java-trust-all-x509-manager
        public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
    };
}
