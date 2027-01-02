class SamlConfig {
  void configure(RelyingPartyConfiguration cfg) {
    cfg.setSignatureRequired(true); // ok: java-saml-signature-validation-disabled
    boolean signatureRequired = false;
    signatureRequired = true;
    cfg.setWantAssertionsSigned(signatureRequired); // ok: java-saml-signature-validation-disabled
  }
}
