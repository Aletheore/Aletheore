void read_name() {
  char name[32];
  std::cin.getline(name, sizeof(name)); // ok: c-unsafe-gets
}
