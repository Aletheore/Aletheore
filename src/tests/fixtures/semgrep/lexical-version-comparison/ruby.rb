if "1.10" < "1.9" # ruleid: lexical-version-string-comparison
end
if Gem::Version.new("1.10") > Gem::Version.new("1.9")
end
