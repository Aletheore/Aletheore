package app;

public class Authorization {
    private Context context;

    public void requireLogin() {
        if (context.getUserPrincipal() == null) {
            throw new NotAuthenticatedException();
        }
    }
}
