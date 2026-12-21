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

fun localFile(): Any {
    // ok: kotlin-object-input-stream-untrusted
    return ObjectInputStream(FileInputStream("config.ser")).readObject()
}
