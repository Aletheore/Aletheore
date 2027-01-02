void read_name(void) {
  char name[32];
  fgets(name, sizeof(name), stdin); // ok: c-unsafe-gets
}
