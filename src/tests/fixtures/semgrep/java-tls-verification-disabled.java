import javax.net.ssl.HostnameVerifier;

class InsecureHostnameVerifier {
    HostnameVerifier verifier = new HostnameVerifier() { // ruleid: java-tls-verification-disabled
        public boolean verify(String host, javax.net.ssl.SSLSession session) {
            return true;
        }
    };

    HostnameVerifier safeVerifier = HttpsURLConnection.getDefaultHostnameVerifier(); // ok: java-tls-verification-disabled
}
