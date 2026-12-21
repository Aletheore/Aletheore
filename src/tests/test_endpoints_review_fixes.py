"""Regressions for review findings on endpoint enrichment: each case failed before its fix."""
from pathlib import Path

from aletheore.endpoints import map_api_endpoints


def mapped(tmp_path: Path, files: dict[str, str]) -> dict[tuple[str, str], object]:
    for rel, text in files.items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    return {(e["method"], e["path"]): (e.get("auth") or {}).get("required") for e in map_api_endpoints(tmp_path)["endpoints"]}


def test_spring_deny_all_ends_the_first_match_search(tmp_path: Path):
    got = mapped(tmp_path, {
        "S.java": 'import org.springframework.web.bind.annotation.*;\n@RestController\nclass C {\n  @GetMapping("/admin/x") public String x() { return ""; }\n'
                  '  @GetMapping("/open") public String y() { return ""; }\n}\n',
        "Cfg.java": 'import org.springframework.security.config.annotation.web.builders.HttpSecurity;\nclass Cfg { void f(HttpSecurity http) throws Exception {\n'
                    ' http.authorizeRequests().antMatchers("/admin/**").denyAll().antMatchers("/admin/**").permitAll().anyRequest().authenticated();\n}}\n',
    })
    # denyAll comes first, so the later permitAll must not make /admin/x look open (False); it stays unknown, never "open".
    assert got[("GET", "/admin/x")] is None
    assert got[("GET", "/open")] is True


def test_yii2_default_routes_are_dropped_only_for_the_application_that_lists_rules(tmp_path: Path):
    got = mapped(tmp_path, {
        "a/config/web.php": "<?php\nreturn ['components'=>['urlManager'=>['rules'=>['GET api/ping'=>'site/ping']]]];\n",
        "a/controllers/SiteController.php": "<?php\nclass SiteController extends \\yii\\web\\Controller {\n  public function actionHidden(){}\n}\n",
        "b/controllers/SiteController.php": "<?php\nclass SiteController extends \\yii\\web\\Controller {\n  public function actionIndex(){}\n  public function actionAbout(){}\n}\n",
    })
    assert ("GET", "/api/ping") in got
    assert ("ANY", "/site/index") in got and ("ANY", "/site/about") in got   # app b has no rules of its own
    assert ("ANY", "/site/hidden") not in got                                # app a does: its rules replace the defaults


def test_wicket_guard_must_sit_directly_above_the_mounted_class(tmp_path: Path):
    got = mapped(tmp_path, {
        "W.java": "public class W extends WebApplication { public void init() {\n  mountPage(\"/b\", B.class);\n  mountPage(\"/c\", C.class);\n} }\n",
        # an annotated class A closes just before B: its annotation is not B's
        "B.java": "import org.apache.wicket.authroles.authorization.strategies.role.annotations.AuthorizeInstantiation;\n"
                  "@AuthorizeInstantiation(\"ADMIN\")\nclass A extends WebPage {}\nclass B extends WebPage {}\n",
        "C.java": "import org.apache.wicket.authroles.authorization.strategies.role.annotations.AuthorizeInstantiation;\n"
                  "@AuthorizeInstantiation(\"USER\")\npublic class C extends WebPage {}\n",
    })
    assert got[("GET", "/b")] is None
    assert got[("GET", "/c")] is True
