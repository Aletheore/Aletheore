using System.IO;
class S { Shop shop;
  void F() {
    File.WriteAllText("/data/a.txt", "x");  // effect: write /data/a.txt
    File.Delete("/data/a.txt");  // effect: delete /data/a.txt
    shop.Delete("a");  // not an effect
  }
}
