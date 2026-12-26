import javax.servlet.http.Cookie;
import javax.servlet.http.HttpServletResponse;

class CookieFlags {
    void insecure(HttpServletResponse response) {
        Cookie cookie = new Cookie("session", "token");
        cookie.setHttpOnly(true);
        response.addCookie(cookie); // ruleid: java-cookie-flags-unset-hint
    }

    void secure(HttpServletResponse response) {
        Cookie cookie = new Cookie("session", "token");
        cookie.setSecure(true);
        cookie.setHttpOnly(true);
        response.addCookie(cookie); // ok: java-cookie-flags-unset-hint
    }

    void secureInReverseOrder(HttpServletResponse response) {
        Cookie cookie = new Cookie("session", "token");
        cookie.setHttpOnly(true);
        cookie.setSecure(true);
        response.addCookie(cookie); // ok: java-cookie-flags-unset-hint
    }
}
