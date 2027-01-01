class SamlConfig {
  void configure(RelyingPartyConfiguration cfg) {
    cfg.setSignatureRequired(false); // ruleid: java-saml-signature-validation-disabled
    boolean signatureRequired = false;
    cfg.setWantAssertionsSigned(signatureRequired); // ruleid: java-saml-signature-validation-disabled
  }
}
