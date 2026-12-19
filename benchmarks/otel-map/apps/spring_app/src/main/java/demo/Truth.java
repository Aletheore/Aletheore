package demo;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.method.HandlerMethod;
import org.springframework.web.servlet.HandlerInterceptor;
import org.springframework.web.servlet.HandlerMapping;
import org.springframework.web.servlet.config.annotation.InterceptorRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

/** Ground truth from Spring MVC's own dispatch: the pattern and method it resolved. */
@Configuration
class Truth implements WebMvcConfigurer {
    @Override
    public void addInterceptors(InterceptorRegistry registry) {
        registry.addInterceptor(new HandlerInterceptor() {
            @Override
            public boolean preHandle(HttpServletRequest req, HttpServletResponse res, Object handler) {
                if (handler instanceof HandlerMethod hm && req.getDispatcherType() != jakarta.servlet.DispatcherType.ERROR) {
                    Object pattern = req.getAttribute(HandlerMapping.BEST_MATCHING_PATTERN_ATTRIBUTE);
                    res.setHeader("X-Truth-Route", String.valueOf(pattern));
                    res.setHeader("X-Truth-Handler", hm.getMethod().getName());
                    res.setHeader("X-Truth-File", "src/main/java/demo/" + hm.getBeanType().getSimpleName() + ".java");
                }
                return true;
            }
        });
    }
}
