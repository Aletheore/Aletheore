if (marker.exists()) { // ok: kotlin-toctou-path-hint
    return file.readText()
}
return file.readText() // ok: kotlin-toctou-path-hint
