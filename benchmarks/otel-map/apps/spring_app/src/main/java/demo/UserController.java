package demo;

import java.util.Map;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestMethod;
import org.springframework.web.bind.annotation.RestController;

@RestController
public class UserController {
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
