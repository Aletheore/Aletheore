# Dynamic ground truth for Ruby call edges: while a repo's own tests run, every call into a method defined inside the
# repo is recorded with the file:line of the call site that made it.
#   ORACLE_REPO=<repo> ORACLE_OUT=<out.json> ruby -r ./trace_oracle.rb <test runner args>
require "json"
REPO = File.realpath(ENV.fetch("ORACLE_REPO")) + "/"
OUT = ENV.fetch("ORACLE_OUT")
EDGES = Hash.new { |h, k| h[k] = {} }
SELF_PATH = File.realpath(__FILE__)

trace = TracePoint.new(:call) do |tp|
  path = tp.path
  next unless path.start_with?(REPO)
  loc = caller_locations(2, 1)&.first
  next unless loc
  cpath = loc.absolute_path || loc.path
  next unless cpath && cpath.start_with?(REPO)
  EDGES[[cpath.delete_prefix(REPO), loc.lineno]][[path.delete_prefix(REPO), tp.lineno]] = tp.callee_id.to_s
end
at_exit do
  trace.disable
  rows = EDGES.map { |(f, l), targets| { "file" => f, "line" => l, "targets" => targets.map { |(tf, tl), name| [tf, tl, name] } } }
  File.write(OUT, JSON.generate(rows))
  warn "traced #{rows.size} call-site lines"
end
trace.enable
