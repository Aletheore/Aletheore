def begin_oauth(base_url, pipeline):
    state = pipeline.signature  # ruleid: oauth-state-not-random
    params = {"state": state}
    return base_url + "?" + urlencode(params)
