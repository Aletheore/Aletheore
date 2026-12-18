class Sample {
  object Find(HttpRequest request) {
    var searcher = new DirectorySearcher("(uid=" + request.QueryString["uid"] + ")"); // ruleid: csharp-ldap-injection
    return searcher.FindAll();
  }
}
