def f(shop)
  File.write("/data/a.txt", "x")  # effect: write /data/a.txt
  File.delete("/data/a.txt")  # effect: delete /data/a.txt
  shop.write("a", "x")  # not an effect
end
