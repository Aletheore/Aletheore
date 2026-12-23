use std::fs;
fn f(shop: Shop) {
    fs::write("/data/a.txt", "x");  // effect: write /data/a.txt
    fs::remove_file("/data/a.txt");  // effect: delete /data/a.txt
    shop.write("a");  // not an effect
}
