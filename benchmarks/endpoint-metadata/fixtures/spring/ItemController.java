package demo;

import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.access.annotation.Secured;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.web.bind.annotation.*;

import javax.annotation.security.PermitAll;
import javax.annotation.security.RolesAllowed;
import java.util.List;

@RestController
@RequestMapping("/api")
public class ItemController {

    @GetMapping("/health")
    public String health() {
        return "ok";
    }

    @GetMapping("/items")
    @PermitAll
    public List<Item> list() {
        return List.of();
    }

    @GetMapping("/items/{id}")
    @PreAuthorize("isAuthenticated()")
    public Item get(@PathVariable long id) {
        return new Item();
    }

    @PostMapping("/items")
    @ResponseStatus(HttpStatus.CREATED)
    @PreAuthorize("hasRole('ADMIN')")
    public Item create(@RequestBody ItemRequest body) {
        return new Item();
    }

    @DeleteMapping("/items/{id}")
    @Secured("ROLE_ADMIN")
    public ResponseEntity<Void> delete(@PathVariable long id) {
        return ResponseEntity.noContent().build();
    }

    @PutMapping("/items/{id}")
    @RolesAllowed("admin")
    public Item update(@PathVariable long id, @RequestBody ItemRequest body) {
        return new Item();
    }
}
