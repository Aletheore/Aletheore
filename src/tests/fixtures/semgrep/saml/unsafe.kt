fun configure(cfg: RelyingPartyConfiguration) {
    cfg.setWantAssertionsSigned(false) // ruleid: java-saml-signature-validation-disabled
}
