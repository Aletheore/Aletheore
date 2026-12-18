class Lookup {
  Object lookup(Context context) throws Exception {
    return context.lookup("app/profile");
  }
}
