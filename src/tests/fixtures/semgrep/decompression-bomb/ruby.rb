require "zlib"

def unpack(upload)
  expanded = Zlib::Inflate.inflate(upload) # ruleid: unbounded-archive-extraction
  expanded
end

def unpack_bounded(upload, destination)
  reader = Zlib::GzipReader.new(upload)
  remaining = MAX_ENTRY_BYTES
  loop do
    chunk = reader.read([64 * 1024, remaining].min)
    break if chunk.nil? || chunk.empty?
    destination.write(chunk) # ok: unbounded-archive-extraction
    remaining -= chunk.bytesize
    if remaining.zero?
      raise "entry too large" unless reader.read(1).nil?
      break
    end
  end
ensure
  reader&.close
end
