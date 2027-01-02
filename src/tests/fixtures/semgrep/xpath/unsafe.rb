def find_user(doc)
  doc.xpath("//user[@name='#{params[:name]}']") # ruleid: ruby-xpath-injection
  doc.xpath("//user[@name=$name]", nil, { "name" => params[:name] }) # ok: ruby-xpath-injection
  doc.xpath("//user[@active='true']") # ok: ruby-xpath-injection
end
