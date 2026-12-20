package app;

public class ItemServiceGuard implements ItemService {
    private Authorization authorization;
    private ItemService delegate;

    public String all() { return delegate.all(); }

    public String add(String body) {
        authorization.requireLogin();
        return delegate.add(body);
    }
}
