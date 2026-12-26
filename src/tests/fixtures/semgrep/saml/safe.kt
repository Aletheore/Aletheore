fun configure(cfg: RelyingPartyConfiguration) {
    cfg.setSignatureRequired(true) // ok: java-saml-signature-validation-disabled
    val signatureRequired = true
    cfg.setWantAssertionsSigned(signatureRequired) // ok: java-saml-signature-validation-disabled
    var overwritten = false
    overwritten = true
    cfg.setSignatureRequired(overwritten) // ok: java-saml-signature-validation-disabled
}
