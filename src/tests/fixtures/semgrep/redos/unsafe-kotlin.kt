fun handler(call: ApplicationCall): Boolean {
    val value = call.receiveParameters()["value"] ?: ""
    return Regex("(a+)+$").containsMatchIn(value) // ruleid: kotlin-regex-redos-taint-hint
}
