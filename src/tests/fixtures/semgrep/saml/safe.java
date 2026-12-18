class SamlConfig {
  void configure(RelyingPartyConfiguration cfg) {
    cfg.setSignatureRequired(true);
  }
}
