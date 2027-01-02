from utilmeta.core import api


class RootAPI(api.API):
    @api.get("/me", security=[{"jwt": ["login"]}])
    def me(self):
        pass

    @api.get("/open", security=[])
    def open_data(self):
        pass
