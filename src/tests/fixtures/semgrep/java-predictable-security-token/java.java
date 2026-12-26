import java.util.Random;
import java.security.SecureRandom;
import javax.servlet.http.Cookie;

class PredictableSecurityToken {
  void weak(HttpServletRequest request, HttpServletResponse response) {
    double value = Math.random();
    String rememberMeKey = Double.toString(value);
    response.addCookie(new Cookie("remember", rememberMeKey)); // ruleid: java-predictable-security-token
    request.getSession().setAttribute("rememberMeKey", rememberMeKey); // ruleid: java-predictable-security-token

    byte[] weakBytes = new byte[10];
    new java.util.Random().nextBytes(weakBytes); // ruleid: java-predictable-random-bytes-token
    String apiKey = org.owasp.esapi.ESAPI.encoder().encodeForBase64(weakBytes, true);
    request.getSession().setAttribute("apiKey", apiKey);

    double displayJitter = new Random().nextDouble();
    response.getWriter().println(displayJitter); // ok: java-predictable-security-token
  }

  void safe(HttpServletRequest request) {
    byte[] bytes = new byte[32];
    new SecureRandom().nextBytes(bytes);
    String sessionToken = java.util.Base64.getEncoder().encodeToString(bytes);
    request.getSession().setAttribute("sessionToken", sessionToken); // ok: java-predictable-security-token
    byte[] secureBytes = new byte[32];
    new SecureRandom().nextBytes(secureBytes);
    String secureApiKey = org.owasp.esapi.ESAPI.encoder().encodeForBase64(secureBytes, true);
    request.getSession().setAttribute("secureApiKey", secureApiKey); // ok: java-predictable-random-bytes-token
  }
}
