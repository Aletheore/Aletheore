// ruleid-next-line: csrf-disabled-java
http.csrf(csrf -> csrf.disable());
// ok: csrf-disabled-java
http.csrf(csrf -> csrf.enable());
