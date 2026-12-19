fun lookup(context: Context) {
    context.lookup("java:comp/env/jdbc/main") // ok: java-jndi-injection
}
