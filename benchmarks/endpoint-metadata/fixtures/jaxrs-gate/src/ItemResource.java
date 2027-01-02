package app;

import javax.ws.rs.*;

@Path("/items")
public interface ItemResource {
    @GET
    String list();

    @POST
    String create(String body);
}
