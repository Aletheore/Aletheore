package fixtures.semgrep

import java.io.FileInputStream
import java.io.ObjectInputStream

suspend fun ktorDirect(call: ApplicationCall): Any {
    // ruleid: kotlin-object-input-stream-untrusted
    return ObjectInputStream(call.receiveStream()).readObject()
}

suspend fun ktorVariable(call: ApplicationCall): Any {
    val bytes = call.receive<ByteArray>()
    val input = ObjectInputStream(ByteArrayInputStream(bytes))
    // ruleid: kotlin-object-input-stream-untrusted
    return input.readObject()
}

fun springServlet(request: HttpServletRequest): Any {
    // ruleid: kotlin-object-input-stream-untrusted
    return ObjectInputStream(request.inputStream).readObject()
}

fun springUpload(file: MultipartFile): Any {
    // ruleid: kotlin-object-input-stream-untrusted
    return ObjectInputStream(file.inputStream).use { it.readObject() }
}

fun springUploadBlock(file: MultipartFile): Any {
    // ruleid: kotlin-object-input-stream-untrusted
    return ObjectInputStream(file.inputStream).use { stream ->
        log("reading")
        stream.readObject()
    }
}

fun springBody(@RequestBody body: ByteArray): Any {
    // ruleid: kotlin-object-input-stream-untrusted
    return ObjectInputStream(ByteArrayInputStream(body)).readObject()
}

fun filtered(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    val input = ObjectInputStream(request.inputStream)
    input.setObjectInputFilter(filter)
    // ok: kotlin-object-input-stream-untrusted
    return input.readObject()
}

fun filteredProperty(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    val input = ObjectInputStream(request.inputStream)
    input.objectInputFilter = filter
    // ok: kotlin-object-input-stream-untrusted
    return input.readObject()
}

fun filteredUse(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    // ok: kotlin-object-input-stream-untrusted
    return ObjectInputStream(request.inputStream).use {
        it.setObjectInputFilter(filter)
        it.readObject()
    }
}

fun filterRemoved(request: HttpServletRequest): Any {
    val input = ObjectInputStream(request.inputStream)
    input.setObjectInputFilter(null)
    // ruleid: kotlin-object-input-stream-untrusted
    return input.readObject()
}

fun valUse(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    val input = ObjectInputStream(request.inputStream)
    // ruleid: kotlin-object-input-stream-untrusted
    return input.use {
        it.readObject()
    }
}

fun valUseFiltered(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    val input = ObjectInputStream(request.inputStream)
    // ok: kotlin-object-input-stream-untrusted
    return input.use {
        it.setObjectInputFilter(filter)
        it.readObject()
    }
}

fun nullFilterInUse(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    // ruleid: kotlin-object-input-stream-untrusted
    return ObjectInputStream(request.inputStream).use {
        it.setObjectInputFilter(null)
        it.readObject()
    }
}

fun nullFilterPropertyInUse(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    // ruleid: kotlin-object-input-stream-untrusted
    return ObjectInputStream(request.inputStream).use {
        it.objectInputFilter = null
        it.readObject()
    }
}

fun filterAfterRead(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    // ruleid: kotlin-object-input-stream-untrusted
    return ObjectInputStream(request.inputStream).use {
        val value = it.readObject()
        it.setObjectInputFilter(filter)
        value
    }
}

suspend fun ktorRenamed(ctx: ApplicationCall): Any {
    // ruleid: kotlin-object-input-stream-untrusted
    return ObjectInputStream(ctx.receiveStream()).readObject()
}

suspend fun ApplicationCall.ktorImplicit(): Any {
    // ruleid: kotlin-object-input-stream-untrusted
    return ObjectInputStream(receiveStream()).readObject()
}

fun nullThenFilterInUse(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    // ok: kotlin-object-input-stream-untrusted
    return ObjectInputStream(request.inputStream).use {
        it.setObjectInputFilter(null)
        it.setObjectInputFilter(filter)
        it.readObject()
    }
}

fun nullTwiceInUse(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    // ruleid: kotlin-object-input-stream-untrusted
    return ObjectInputStream(request.inputStream).use {
        it.setObjectInputFilter(null)
        it.setObjectInputFilter(null)
        it.readObject()
    }
}

fun filterThenNullInUse(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    // ruleid: kotlin-object-input-stream-untrusted
    return ObjectInputStream(request.inputStream).use {
        it.setObjectInputFilter(filter)
        it.setObjectInputFilter(null)
        it.readObject()
    }
}

fun filterThenNullPropertyInUse(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    // ruleid: kotlin-object-input-stream-untrusted
    return ObjectInputStream(request.inputStream).use { stream ->
        stream.objectInputFilter = filter
        stream.objectInputFilter = null
        stream.readObject()
    }
}

fun nullFilterNullInUse(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    // ruleid: kotlin-object-input-stream-untrusted
    return ObjectInputStream(request.inputStream).use {
        it.setObjectInputFilter(null)
        it.objectInputFilter = filter
        it.setObjectInputFilter(null)
        it.readObject()
    }
}

fun valUseNullTwice(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    val input = ObjectInputStream(request.inputStream)
    // ruleid: kotlin-object-input-stream-untrusted
    return input.use {
        it.objectInputFilter = null
        it.objectInputFilter = null
        it.readObject()
    }
}

fun valUseFilterThenNull(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    val input = ObjectInputStream(request.inputStream)
    // ruleid: kotlin-object-input-stream-untrusted
    return input.use { stream ->
        stream.setObjectInputFilter(filter)
        stream.setObjectInputFilter(null)
        stream.readObject()
    }
}

fun filterThenRemoved(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    val input = ObjectInputStream(request.inputStream)
    input.setObjectInputFilter(filter)
    input.setObjectInputFilter(null)
    // ruleid: kotlin-object-input-stream-untrusted
    return input.readObject()
}

fun filterThenRemovedProperty(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    val input = ObjectInputStream(request.inputStream)
    input.objectInputFilter = filter
    input.objectInputFilter = null
    // ruleid: kotlin-object-input-stream-untrusted
    return input.readObject()
}

fun filterOnOtherStreamInUse(request: HttpServletRequest, other: ObjectInputStream, filter: ObjectInputFilter): Any {
    // ruleid: kotlin-object-input-stream-untrusted
    return ObjectInputStream(request.inputStream).use {
        other.setObjectInputFilter(filter)
        it.readObject()
    }
}

fun filterRestoredInUse(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    // ok: kotlin-object-input-stream-untrusted
    return ObjectInputStream(request.inputStream).use {
        it.setObjectInputFilter(filter)
        it.setObjectInputFilter(null)
        it.setObjectInputFilter(filter)
        it.readObject()
    }
}

fun nullTwiceThenFilterPropertyInUse(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    // ok: kotlin-object-input-stream-untrusted
    return ObjectInputStream(request.inputStream).use { stream ->
        stream.objectInputFilter = null
        stream.objectInputFilter = null
        stream.objectInputFilter = filter
        stream.readObject()
    }
}

fun valUseFilterRestored(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    val input = ObjectInputStream(request.inputStream)
    // ok: kotlin-object-input-stream-untrusted
    return input.use {
        it.objectInputFilter = filter
        it.objectInputFilter = null
        it.setObjectInputFilter(filter)
        it.readObject()
    }
}

fun filterRestoredNamedInUse(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    // ok: kotlin-object-input-stream-untrusted
    return ObjectInputStream(request.inputStream).use { stream ->
        stream.objectInputFilter = filter
        stream.objectInputFilter = null
        stream.objectInputFilter = filter
        stream.readObject()
    }
}

fun valUseFilterRestoredSameSetter(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    val input = ObjectInputStream(request.inputStream)
    // ok: kotlin-object-input-stream-untrusted
    return input.use {
        it.setObjectInputFilter(filter)
        it.setObjectInputFilter(null)
        it.setObjectInputFilter(filter)
        it.readObject()
    }
}

fun valUseFilterRestoredNamed(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    val input = ObjectInputStream(request.inputStream)
    // ok: kotlin-object-input-stream-untrusted
    return input.use { stream ->
        stream.setObjectInputFilter(filter)
        stream.setObjectInputFilter(null)
        stream.setObjectInputFilter(filter)
        stream.readObject()
    }
}

fun nullFilterNullFilterInUse(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    // ok: kotlin-object-input-stream-untrusted
    return ObjectInputStream(request.inputStream).use {
        it.setObjectInputFilter(null)
        it.setObjectInputFilter(filter)
        it.setObjectInputFilter(null)
        it.setObjectInputFilter(filter)
        it.readObject()
    }
}

fun filterRestoredThenNullInUse(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    // ruleid: kotlin-object-input-stream-untrusted
    return ObjectInputStream(request.inputStream).use {
        it.setObjectInputFilter(filter)
        it.setObjectInputFilter(null)
        it.setObjectInputFilter(filter)
        it.setObjectInputFilter(null)
        it.readObject()
    }
}

fun valUseFilterRestoredThenNull(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    val input = ObjectInputStream(request.inputStream)
    // ruleid: kotlin-object-input-stream-untrusted
    return input.use { stream ->
        stream.setObjectInputFilter(filter)
        stream.objectInputFilter = null
        stream.setObjectInputFilter(filter)
        stream.setObjectInputFilter(null)
        stream.readObject()
    }
}

fun filterRestored(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    val input = ObjectInputStream(request.inputStream)
    input.setObjectInputFilter(filter)
    input.setObjectInputFilter(null)
    input.setObjectInputFilter(filter)
    // ok: kotlin-object-input-stream-untrusted
    return input.readObject()
}

fun nullAfterReadInUse(request: HttpServletRequest, filter: ObjectInputFilter): Any {
    // ok: kotlin-object-input-stream-untrusted
    return ObjectInputStream(request.inputStream).use {
        it.setObjectInputFilter(filter)
        val value = it.readObject()
        it.setObjectInputFilter(null)
        value
    }
}

fun localFileNullFilter(): Any {
    val input = ObjectInputStream(FileInputStream("config.ser"))
    input.setObjectInputFilter(null)
    // ok: kotlin-object-input-stream-untrusted
    return input.readObject()
}

fun localFile(): Any {
    // ok: kotlin-object-input-stream-untrusted
    return ObjectInputStream(FileInputStream("config.ser")).readObject()
}
