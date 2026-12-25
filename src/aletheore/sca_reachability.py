Warning: truncated output (original token count: 42346)
Total output lines: 3311

"""Attach conservative package/symbol reachability evidence to SCA findings.

OSV's Go database can name affected package symbols. For those advisories,
this module matches direct imported calls and u…42246 tokens truncated…d function-value dispatch are not modeled",
                }
        else:
            finding["reachability"] = {"status": "unknown", "basis": graph_reason or "Go symbol analysis was unavailable"}

