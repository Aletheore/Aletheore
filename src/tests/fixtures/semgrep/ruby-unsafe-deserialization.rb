def unsafe_load(data)
  Marshal.load(data) # ruleid: ruby-unsafe-deserialization
end

def safe_json(data)
  JSON.parse(data) # ok: ruby-unsafe-deserialization
end
