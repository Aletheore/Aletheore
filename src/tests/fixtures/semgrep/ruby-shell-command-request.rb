require "open3"
require "shellwords"

# ruleid: ruby-shell-command-request
system("ls #{params[:dir]}")
# ruleid: ruby-shell-command-request
Kernel.system("grep #{request.params[:q]} /var/log/app.log")
# ruleid: ruby-shell-command-request
exec("cat #{cookies[:file]}")
# ruleid: ruby-shell-command-request
spawn("tail -n 10 #{params[:log]}")
# ruleid: ruby-shell-command-request
`ls #{params[:dir]}`
# ruleid: ruby-shell-command-request
%x(ls #{request.query_parameters[:dir]})
# ruleid: ruby-shell-command-request
IO.popen("ls #{params[:dir]}", "r")
# ruleid: ruby-shell-command-request
Open3.capture2("wc -l #{params[:path]}")
# ruleid: ruby-shell-command-request
Open3.capture3("diff #{cookies[:a]} /tmp/ref")
# ruleid: ruby-shell-command-request
Open3.popen3("sh -c #{request.body.read}")

cmd = params[:cmd]
# ruleid: ruby-shell-command-request
system(cmd)
dir = cookies[:dir]
# ruleid: ruby-shell-command-request
`ls #{dir}`

# Partial sanitization leaves trailing tainted input reported.
# ruleid: ruby-shell-command-request
system("ls #{Shellwords.escape(params[:a])} ; #{params[:b]}")

# Array-form IO.popen with a tainted executable is still dangerous.
# ruleid: ruby-shell-command-request
IO.popen([params[:bin], "--version"])

# Safe: sanitized with Shellwords.escape / shellescape.
# ok: ruby-shell-command-request
system("ls #{Shellwords.escape(params[:dir])}")
# ok: ruby-shell-command-request
exec("ping -c 1 #{::Shellwords.shellescape(request.params[:host])}")
safe_arg = params[:arg].shellescape
# ok: ruby-shell-command-request
`ls #{safe_arg}`
# ok: ruby-shell-command-request
%x(ls #{cookies[:dir].shellescape})
# ok: ruby-shell-command-request
Open3.capture3("grep foo #{Shellwords.escape(params[:file])}")

# Safe: multi-argument calls bypass the shell.
# ok: ruby-shell-command-request
system("ls", params[:dir])
# ok: ruby-shell-command-request
exec("grep", "-n", params[:pattern], "/var/log/app.log")
# ok: ruby-shell-command-request
spawn("cat", cookies[:file])
# ok: ruby-shell-command-request
Open3.capture2("ls", params[:dir])
# ok: ruby-shell-command-request
Open3.capture3("ls", "-la", params[:dir])
# ok: ruby-shell-command-request
Open3.popen3("cat", request.params[:file])

# Safe: array-form IO.popen with literal executable, non-command args, literals, and other receivers.
# ok: ruby-shell-command-request
IO.popen(["ls", "-la", params[:dir]], "r")
# ok: ruby-shell-command-request
IO.popen("date", params[:mode])
# ok: ruby-shell-command-request
system("ls -la /tmp")
# ok: ruby-shell-command-request
`whoami`
# ok: ruby-shell-command-request
%x(whoami)
# ok: ruby-shell-command-request
runner.exec(params[:cmd])
