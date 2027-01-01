import java.net.http.HttpClient;
import java.time.Duration;

class HttpNoTimeout {
    Object unbounded(String url) throws Exception {
        return new URL(url).openConnection(); // ruleid: java-http-no-timeout
    }

    Object configured(String url) throws Exception {
        return HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(1)).build(); // ok: java-http-no-timeout
    }
}
