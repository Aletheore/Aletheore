const samlOptions: SamlConfig = { validateInResponseTo: "always" }; // ok: javascript-saml-inresponse-to-disabled
const strategy = new SAMLStrategy(samlOptions);
