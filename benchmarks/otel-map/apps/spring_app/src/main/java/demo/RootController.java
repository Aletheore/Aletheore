package demo;

import java.util.Map;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
public class RootController {
    @GetMapping("/")
    public Map<String, Object> index() { return Map.of("ok", true); }

    @GetMapping("/health")
    public Map<String, Object> health() { return Map.of("ok", true); }

    @PostMapping("/orders")
    public ResponseEntity<Map<String, Object>> createOrder() {
        return ResponseEntity.status(201).body(Map.of("created", true));
    }
}
