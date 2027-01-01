const spInitiated = { issuer: "https://idp.example", validateInResponseTo: "always" }; // ok: javascript-saml-inresponse-to-disabled
const idpInitiated = { validateInResponseTo: "ifPresent", rejectReplayedAssertions: true }; // ok: javascript-saml-inresponse-to-disabled
const unrelatedLegacyConfig = { validateInResponseTo: false }; // ok: javascript-saml-inresponse-to-disabled
