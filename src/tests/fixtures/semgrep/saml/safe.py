from onelogin.saml2.settings import OneLogin_Saml2_Settings

settings = OneLogin_Saml2_Settings({
    "strict": True,  # ok: python-saml-strict-validation-disabled
    "sp": {},
    "idp": {},
})

unrelated = {"strict": False}  # ok: python-saml-strict-validation-disabled
other = object()
