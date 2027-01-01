def f(job)
  system("git status")  # effect: run git
  job.system("git status")  # not an effect
end
