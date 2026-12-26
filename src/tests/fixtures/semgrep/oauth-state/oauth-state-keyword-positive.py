def begin_oauth(client, pipeline):
    state = pipeline.signature  # ruleid: oauth-state-not-random
    client.authorize_redirect(state=state)
