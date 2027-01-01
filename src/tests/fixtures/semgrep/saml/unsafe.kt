fun configure(cfg: RelyingPartyConfiguration) {
    cfg.setWantAssertionsSigned(false) // ruleid: java-saml-signature-validation-disabled
    val signatureRequired = false
    cfg.setSignatureRequired(signatureRequired) // ruleid: java-saml-signature-validation-disabled
}
