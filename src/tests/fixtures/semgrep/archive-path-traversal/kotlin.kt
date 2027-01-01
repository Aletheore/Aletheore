class UnsafeShadowCopyAction {
    private fun visitFile(details: FileCopyDetails) {
        val path = details.path
        details.writeToZip(path)
    }

    private fun FileCopyDetails.writeToZip(entryName: String, bytes: ByteArray? = null) {
        val entry = zipEntry(entryName)
        zipOutStream.putNextEntry(entry) // native finding: kotlin-unsafe-archive-member-path
    }

    private fun writeGeneratedEntry(details: FileCopyDetails) {
        details.writeToZip("safe.txt")
    }
}
