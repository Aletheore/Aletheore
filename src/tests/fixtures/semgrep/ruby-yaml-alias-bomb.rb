def parse_untrusted(data)
  YAML.safe_load(data, aliases: true) # ruleid: ruby-yaml-alias-bomb
end

def parse_without_aliases(data)
  YAML.safe_load(data, aliases: false) # ok: ruby-yaml-alias-bomb
end
