package demo;

import java.util.List;
import java.util.Map;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1/items")
public class ItemController {
    @GetMapping
    public Map<String, Object> listItems() { return Map.of("items", List.of()); }

    @GetMapping("/{id}")
    public Map<String, Object> getItem(@PathVariable int id) { return Map.of("id", id); }
}
