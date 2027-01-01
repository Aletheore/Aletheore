# ruleid-next-line: csrf-disabled-ruby
skip_before_action :verify_authenticity_token
# ok: csrf-disabled-ruby
protect_from_forgery with: :exception
