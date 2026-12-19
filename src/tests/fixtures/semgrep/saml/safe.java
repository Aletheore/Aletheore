class SamlConfig {
  void configure(RelyingPartyConfiguration cfg) {
    cfg.setSignatureRequired(true); // ok: java-saml-signature-validation-disabled
  }
}
