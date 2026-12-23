import java.io.File
fun f(note: Note) {
  File("/data/a.txt").writeText("x")  // effect: write /data/a.txt
  File("/data/a.txt").delete()  // effect: delete /data/a.txt
  note.writeText("x")  // not an effect
}
