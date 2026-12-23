#include <filesystem>
#include <fstream>
void f(Shop &shop) {
  std::ofstream out("/data/a.txt");  // effect: write /data/a.txt
  std::filesystem::remove("/data/a.txt");  // effect: delete /data/a.txt
  shop.remove("a");  // not an effect
}
