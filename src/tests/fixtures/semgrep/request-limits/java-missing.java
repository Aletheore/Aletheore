// ruleid: request-size-limit-not-obvious
@SpringBootApplication
class App {
  void upload(MultipartFile file) throws Exception { file.getInputStream().readAllBytes(); }
}
