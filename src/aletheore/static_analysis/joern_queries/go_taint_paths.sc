// Focused Go HTTP-input to command-execution flows. Joern's graph-based
// dataflow engine proves the path; the source/sink name lists are deliberately
// visible here so coverage can be expanded without implying universal taint.
import io.shiftleft.codepropertygraph.generated.nodes._
import io.joern.dataflowengineoss.language.Path
import io.joern.dataflowengineoss.queryengine.{EngineConfig, EngineContext}

def jsonEscape(s: String): String =
  s.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n").replace("\r", "\\r")

def nodeJson(node: StoredNode): String = {
  val file = node.file.name.headOption.getOrElse("")
  val line = node.lineNumber.getOrElse(0)
  val code = node.code
  val method = node.method.name.headOption.getOrElse("")
  s"{\"file\":\"${jsonEscape(file)}\",\"line\":$line,\"code\":\"${jsonEscape(code)}\",\"method\":\"${jsonEscape(method)}\"}"
}

@main def main(cpgPath: String, outputPath: String): Unit = {
  importCpg(cpgPath)
  implicit val context: EngineContext = EngineContext(config = EngineConfig(maxCallDepth = 10))
  val sources = cpg.call.name("(?i).*(FormValue|PostFormValue|Query|GetQuery|Param|URLParam|Header|Cookie)$").l
  val sinks = cpg.call.name("(?i)(Command|CommandContext|Start|Run|Exec|ExecContext)$").l
  val paths = scala.collection.mutable.ListBuffer[String]()
  sinks.foreach { sink =>
    sink.argument.reachableByFlows(sources).l.take(500 - paths.size).foreach { flow =>
      val nodes = flow.elements
      if (nodes.size >= 2 && paths.size < 500) {
        val serialized = nodes.map(nodeJson).mkString(",")
        paths += s"{\"category\":\"http-input-to-command-execution\",\"source\":${nodeJson(nodes.head)},\"sink\":${nodeJson(nodes.last)},\"nodes\":[$serialized]}"
      }
    }
  }
  better.files.File(outputPath).writeText("[" + paths.mkString(",") + "]")
}
