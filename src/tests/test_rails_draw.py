from aletheore.endpoints import map_api_endpoints


def test_drawn_routes_compose_scopes_and_follow_nested_draws(tmp_path):
    config = tmp_path / 'config'
    (config / 'routes').mkdir(parents=True)
    (config / 'routes.rb').write_text('''Rails.application.routes.draw do
 namespace :api do
  draw :v1
 end
end
''')
    (config / 'routes' / 'v1.rb').write_text('''namespace :v1 do
 resources :markers, only: [:index, :create]
 draw :nested
end
''')
    (config / 'routes' / 'nested.rb').write_text('''get "health", to: "health#show"
draw :v1
''')
    routes = map_api_endpoints(tmp_path)['endpoints']
    by = {(e['method'], e['path'], e['handler'], e['file']) for e in routes if e.get('framework') == 'rails'}
    assert ('POST','api/v1/markers','api/v1/markers#create','config/routes/v1.rb') in by
    assert ('GET','api/v1/health','api/v1/health#show','config/routes/nested.rb') in by
    assert len(by) == 3


def test_draw_does_not_load_unreferenced_or_ignored_files(tmp_path):
    config = tmp_path / 'config'
    (config / 'routes').mkdir(parents=True)
    (config / 'routes.rb').write_text('Rails.application.routes.draw do\n draw :active\nend\n')
    (config / 'routes' / 'active.rb').write_text('get "active", to: "a#index"\n')
    (config / 'routes' / 'unused.rb').write_text('get "unused", to: "a#index"\n')
    result = map_api_endpoints(tmp_path, ignored_paths=['config/routes/active.rb'])
    assert not any(e.get('path') in ('active', 'unused') for e in result['endpoints'])


def test_drawn_rails_symbol_route_with_explicit_handler(tmp_path):
    config = tmp_path / 'config'
    (config / 'routes').mkdir(parents=True)
    (config / 'routes.rb').write_text('Rails.application.routes.draw do\n draw :api\nend\n')
    (config / 'routes' / 'api.rb').write_text('''namespace :api do
 namespace :v1 do
  namespace :emails do
   get :check_confirmation, to: 'confirmations#check'
  end
 end
end
''')
    routes = map_api_endpoints(tmp_path)['endpoints']
    assert any(e.get('path') == 'api/v1/emails/check_confirmation' and e.get('method') == 'GET' for e in routes)


def test_drawn_route_prefix_recomputed_when_only_parent_changes(tmp_path):
    config = tmp_path / 'config'
    (config / 'routes').mkdir(parents=True)
    root = config / 'routes.rb'
    root.write_text('namespace :v1 do\n draw :api\nend\n')
    (config / 'routes' / 'api.rb').write_text('get "users", to: "users#index"\n')
    first = map_api_endpoints(tmp_path)['endpoints']
    cached = {}
    for entry in first:
        cached.setdefault(entry['file'], []).append(entry)
    root.write_text('namespace :v2 do\n draw :api\nend\n')
    second = map_api_endpoints(tmp_path, unchanged_endpoints=cached)['endpoints']
    assert any(e.get('path') == 'v2/users' for e in second)
    assert not any(e.get('path') == 'v1/users' for e in second)


def test_missing_dynamic_and_cyclic_draws_are_reported(tmp_path):
    config = tmp_path / 'config'
    (config / 'routes').mkdir(parents=True)
    (config / 'routes.rb').write_text('''Rails.application.routes.draw do
 draw :missing
 draw dynamic_name
 draw "api#{suffix}"
 draw :loop
end
''')
    (config / 'routes' / 'loop.rb').write_text('draw :loop\n')
    result = map_api_endpoints(tmp_path)
    issues = result['unresolved_includes']
    assert sum(x['reason'] == 'dynamic or unsupported route include' for x in issues) == 2
    assert any(x['reason'] == 'route include not present or not visible' for x in issues)
    assert any(x['reason'] == 'cyclic route include' for x in issues)


def test_rails_controller_change_reaches_drawn_route_and_client(tmp_path):
    from aletheore.evidence import scan_repository
    from aletheore.change_impact import change_impact
    (tmp_path/'config/routes').mkdir(parents=True)
    (tmp_path/'app/controllers/api').mkdir(parents=True)
    (tmp_path/'config/routes.rb').write_text('Rails.application.routes.draw do\n namespace :api do\n draw :users\n end\nend\n')
    (tmp_path/'config/routes/users.rb').write_text('get "users/:id", to: "users#show"\n')
    (tmp_path/'app/controllers/api/users_controller.rb').write_text('''class UsersController
  def show
    render json: {ok: true}
  end
end
''')
    (tmp_path/'client.js').write_text('fetch("/api/users/42");')
    evidence = scan_repository(tmp_path, check_vulnerabilities=False, check_licenses=False,
                               scan_git_history=False, check_static_analysis=False)
    result = change_impact(evidence, tmp_path, targets=['app/controllers/api/users_controller.rb:UsersController.show'])
    assert len(result['endpoints']) == 1
    assert result['endpoints'][0]['handler_file'] == 'app/controllers/api/users_controller.rb'
    assert result['endpoints'][0]['handler_mapped'] is True
    assert len(result['http_clients']) == 1 and result['http_clients'][0]['call_file'] == 'client.js'


def test_rails_route_file_change_reaches_frontend(tmp_path):
    from aletheore.evidence import scan_repository
    from aletheore.change_impact import change_impact
    (tmp_path/'config').mkdir()
    (tmp_path/'app/controllers').mkdir(parents=True)
    (tmp_path/'config/routes.rb').write_text('Rails.application.routes.draw do\n get "users", to: "users#index"\nend\n')
    (tmp_path/'app/controllers/users_controller.rb').write_text('class UsersController\n def index; end\nend\n')
    (tmp_path/'client.js').write_text('fetch("/users");')
    evidence = scan_repository(tmp_path, check_vulnerabilities=False, check_licenses=False,
                               scan_git_history=False, check_static_analysis=False)
    result = change_impact(evidence, tmp_path, targets=['config/routes.rb'])
    assert any(e['via'] == 'route file' for e in result['endpoints'])
    assert any(c['call_file'] == 'client.js' for c in result['http_clients'])
