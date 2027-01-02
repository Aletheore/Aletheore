package auth

import saml "github.com/russellhaering/gosaml2"

var verified = saml.SAMLServiceProvider{
	SkipSignatureValidation: false, // ok: go-saml-signature-validation-disabled
}

func keepValidation(sp *saml.SAMLServiceProvider) {
	sp.SkipSignatureValidation = false // ok: go-saml-signature-validation-disabled
}
