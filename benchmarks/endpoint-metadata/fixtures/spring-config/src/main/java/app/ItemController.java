package app;

import org.springframework.web.bind.annotation.*;

@RestController
public class ItemController {
    @GetMapping("/health")
    public String health() { return "ok"; }

    @GetMapping("/items/{id}")
    public String item(@PathVariable String id) { return id; }

    @PostMapping("/items")
    public String create() { return "x"; }

    @GetMapping("/reports/summary")
    public String summary() { return "s"; }
}
