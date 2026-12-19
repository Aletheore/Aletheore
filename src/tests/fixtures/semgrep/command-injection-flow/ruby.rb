system("sh -c '" + params[:command] + "'") # ruleid: command-injection-ruby-hint
system("sh -c 'git show " + Shellwords.escape(params[:revision]) + "'") # ok: command-injection-ruby-hint
system("git", "status", params[:path]) # ok: command-injection-ruby-hint
