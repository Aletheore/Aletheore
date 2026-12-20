package demo;

import io.micronaut.http.HttpStatus;
import io.micronaut.http.annotation.*;
import io.micronaut.security.annotation.Secured;
import io.micronaut.security.rules.SecurityRule;

@Controller("/items")
public class ItemController {

    @Get("/public")
    @Secured(SecurityRule.IS_ANONYMOUS)
    public String open() {
        return "open";
    }

    @Get("/mine")
    @Secured(SecurityRule.IS_AUTHENTICATED)
    public String mine() {
        return "mine";
    }

    @Post
    @Status(HttpStatus.CREATED)
    @Secured({"ROLE_ADMIN"})
    public Item create(@Body ItemRequest body) {
        return new Item();
    }

    @Get("/plain")
    public String plain() {
        return "plain";
    }
}
