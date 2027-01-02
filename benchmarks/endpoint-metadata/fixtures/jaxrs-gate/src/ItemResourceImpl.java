package app;

public class ItemResourceImpl implements ItemResource {
    private ItemService itemService;

    public String list() { return itemService.all(); }

    public String create(String body) { return itemService.add(body); }
}
