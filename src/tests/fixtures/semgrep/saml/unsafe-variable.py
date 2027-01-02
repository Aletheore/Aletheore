from onelogin.saml2.settings import OneLogin_Saml2_Settings

settings = {"strict": False, "sp": {}, "idp": {}}
config = OneLogin_Saml2_Settings(settings)  # ruleid: python-saml-strict-validation-disabled
