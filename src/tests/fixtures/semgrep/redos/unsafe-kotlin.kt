fun handler(call: ApplicationCall): Boolean {
    val value = call.receiveParameters()["value"] ?: ""
    Regex("(a+)+$").containsMatchIn(value) // ruleid: kotlin-regex-redos-taint-hint
    return Regex("((a|b)+)+$", RegexOption.IGNORE_CASE).containsMatchIn(value) // ruleid: kotlin-regex-redos-taint-hint
}
