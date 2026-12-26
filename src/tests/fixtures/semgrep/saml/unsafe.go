package auth

import saml "github.com/russellhaering/gosaml2"

var insecure = saml.SAMLServiceProvider{ // ruleid: go-saml-signature-validation-disabled
	SkipSignatureValidation: true,
}

func disableValidation(sp *saml.SAMLServiceProvider) {
	sp.SkipSignatureValidation = true // ruleid: go-saml-signature-validation-disabled
}
