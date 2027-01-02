class ClassPathResource {
    private String path;

    public ClassPathResource(String path, ClassLoader loader) {
        String pathToUse = StringUtils.cleanPath(path); // ruleid: java-classpath-resource-path-unvalidated-hint
        if (pathToUse.startsWith("/")) {
            pathToUse = pathToUse.substring(1);
        }
        this.path = pathToUse;
    }

    public ClassPathResource(String path, ClassLoader loader, boolean validate) { // ok: java-classpath-resource-path-unvalidated-hint
        Assert.isTrue(isValid(path), "Path is not valid");
        String pathToUse = StringUtils.cleanPath(path);
        if (pathToUse.startsWith("/")) {
            pathToUse = pathToUse.substring(1);
        }
        this.path = pathToUse;
    }
}
