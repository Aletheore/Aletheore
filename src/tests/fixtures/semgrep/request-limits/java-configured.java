@SpringBootApplication
@MultipartConfig(maxRequestSize = 1048576) // ok: request-size-limit-not-obvious
class Upload {}
