class Sample {
  object Find() {
    var searcher = new DirectorySearcher("(objectClass=person)");
    return searcher.FindAll(); // ok: csharp-ldap-injection
  }
}
