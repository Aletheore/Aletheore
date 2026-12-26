const samlOptions: SamlConfig = { validateInResponseTo: "never" }; // ruleid: javascript-saml-inresponse-to-disabled
const strategy = new SAMLStrategy(samlOptions);
