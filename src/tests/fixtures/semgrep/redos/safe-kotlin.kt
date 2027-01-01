fun handler(call: ApplicationCall): Boolean {
    val value = call.receiveParameters()["value"] ?: ""
    return Regex("^[a-z0-9]+$").containsMatchIn(value) // ok: kotlin-regex-redos-taint-hint
}
