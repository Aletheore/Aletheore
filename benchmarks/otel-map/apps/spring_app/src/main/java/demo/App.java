package demo;

import java.util.Map;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

@SpringBootApplication
public class App {
    public static void main(String[] args) {
        SpringApplication.run(App.class, args);
    }
}

@RestController
class RootController {
    @GetMapping("/")
    public Map<String, Object> index() { return Map.of("ok", true); }

    @GetMapping("/health")
    public Map<String, Object> health() { return Map.of("ok", true); }

    @PostMapping("/orders")
    public ResponseEntity<Map<String, Object>> createOrder() {
        return ResponseEntity.status(201).body(Map.of("created", true));
    }
}

@RestController
class UserController {
    @GetMapping("/users/me")
    public Map<String, Object> me() { return Map.of("me", true); }

    @GetMapping("/users/{id}")
    public Map<String, Object> getUser(@PathVariable int id) { return Map.of("id", id); }

    @RequestMapping(value = "/users/{uid}/posts/{pid}", method = {RequestMethod.GET, RequestMethod.DELETE})
    public Map<String, Object> userPost(@PathVariable String uid, @PathVariable String pid) {
        return Map.of("user", uid, "post", pid);
    }

    @GetMapping("/files/{*name}")
    public Map<String, Object> getFile(@PathVariable String name) { return Map.of("name", name); }
}

@RestController
@RequestMapping("/api/v1/items")
class ItemController {
    @GetMapping
    public Map<String, Object> listItems() { return Map.of("items", java.util.List.of()); }

    @GetMapping("/{id}")
    public Map<String, Object> getItem(@PathVariable int id) { return Map.of("id", id); }
}
