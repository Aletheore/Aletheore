from aletheore.text_routes import extract_frappe_routes


def test_frappe_handler_shorthand_is_reported_only_when_dispatch_is_present():
    text = '''import frappe
@frappe.whitelist(methods=["POST"])  # deliberate annotation
@rate_limit(limit=300)
def upload_file(): pass
def get_attr(cmd):
    return globals()[cmd]
'''
    routes = extract_frappe_routes(text, 'frappe/handler.py')
    alias = next(e for e in routes if e['path'] == '/api/method/upload_file')
    assert alias['method'] == 'POST' and alias['confidence'] == 'inferred'
    assert alias['line'] == 2
    assert not alias['unresolved']
    assert not any(e['path'] == '/api/method/upload_file' for e in extract_frappe_routes(text, 'app/other.py'))
    assert not any(e['path'] == '/api/method/upload_file' for e in extract_frappe_routes(text.replace('globals()[cmd]', 'other(cmd)'), 'frappe/handler.py'))


def test_inferred_shorthand_route_remains_inferred_when_matched():
    from aletheore.http_client_calls import match_http_calls
    route = {'method':'POST','path':'/api/method/upload_file','file':'frappe/handler.py','line':2,
             'confidence':'inferred','unresolved':False}
    call = {'file':'frontend.ts','line':1,'symbol':'upload','method':'POST','path':'/api/method/upload_file',
            'client':'fetch','source':'tree-sitter','confidence':'matched'}
    links = match_http_calls([call], {'checked':True,'endpoints':[route]})
    assert links[0]['confidence'] == 'inferred' and links[0]['evidence_type'] == 'static-candidate'
