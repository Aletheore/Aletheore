class ClassPathResource {
    private String path;

    public ClassPathResource(String path, ClassLoader loader) { // ruleid: java-classpath-resource-path-unvalidated-hint
        String pathToUse = StringUtils.cleanPath(path);
        if (pathToUse.startsWith("/")) {
            pathToUse = pathToUse.substring(1);
        }
        this.path = pathToUse;
    }
}

class ValidatedClassPathResource {
    private String path;

    public ValidatedClassPathResource(String path, ClassLoader loader) { // ok: java-classpath-resource-path-unvalidated-hint
        Assert.isTrue(isValid(path), "Path is not valid");
        String pathToUse = StringUtils.cleanPath(path);
        if (pathToUse.startsWith("/")) {
            pathToUse = pathToUse.substring(1);
        }
        this.path = pathToUse;
    }
}
