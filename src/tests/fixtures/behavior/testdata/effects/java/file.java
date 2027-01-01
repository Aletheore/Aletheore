import java.nio.file.*;
class S { Shop shop;
  void f() throws Exception {
    Files.writeString(Path.of("/data/a.txt"), "x");  // effect: write /data/a.txt
    Files.delete(Path.of("/data/a.txt"));  // effect: delete /data/a.txt
    shop.delete("a");  // not an effect
  }
}
