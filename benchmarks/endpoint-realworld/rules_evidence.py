"""Real-repository evidence for the rules added from documentation snippets (see RESULTS.md, "Rules for the frameworks the scanner missed").

For each framework, scans a real open-source project (pinned in rules-evidence-pins.txt, cloned into ~/dev/rules-evidence/<name>) and
prints how many routes the rule found next to a naive grep count of the route declarations in that code. The grep is a sanity check, not
ground truth: it over-counts doc comments and container lookups and under-counts chained calls, so read each row, do not sum them.

    python rules_evidence.py            # every row
    python rules_evidence.py tide iris  # some
"""
import re, sys, time
from pathlib import Path
from collections import Counter
sys.path.insert(0,str(Path(__file__).resolve().parents[2] / "src"))
from aletheore.endpoints import map_api_endpoints
R=Path.home()/"dev/rules-evidence"
# (dir, subpath, framework label, naive regex counting the route declarations in source, file suffixes)
T=[("davellanedam_phalcon-micro-rest-api-skeleton","","phalcon",r"\$\w+->(?:get|post|put|delete|patch)\(\s*['\"][^'\"]*['\"]",(".php",)),
   ("hartjo_phalcon-restapi-rain","","phalcon",r"\$\w+->(?:get|post|put|delete|patch)\(\s*['\"][^'\"]*['\"]",(".php",)),
   ("cgmartin_sailsjs-angularjs-bootstrap-example","","sails",r"^\s*['\"](?:(?:get|post|put|delete|patch)\s+)?/[^'\"]*['\"]\s*:",(".js",)),
   ("Wizzercn_NodeWk","","sails",r"^\s*['\"](?:(?:get|post|put|delete|patch)\s+)?/[^'\"]*['\"]\s*:",(".js",)),
   ("bcosca_fatfree","","fatfree",r"\$f3->route\(",(".php",)),
   ("ratpack_ratpack","","ratpack",r"\bchain\s*\.(?:get|post|put|delete)\(",(".java",)),
("http-rs_tide","","tide",r"\.at\(\s*\"[^\"]*\"\s*\)\s*\.(?:get|post|put|delete|patch|all)",(".rs",)),
   ("salvo-rs_salvo","examples","salvo",r"with_path\(\s*\"[^\"]*\"\s*\)(?:\s*\.\w+\([^)]*\))*?\s*\.(?:get|post|put|delete|patch)\(",(".rs",)),
   ("poem-web_poem","examples","poem",r"\.at\(\s*\"[^\"]*\"\s*,\s*(?:get|post|put|delete|patch)\(",(".rs",)),
   ("kataras_iris","_examples","iris",r"\b\w+\.(?:Get|Post|Put|Delete|Patch)\(\s*\"/[^\"]*\"",(".go",)),
   ("vert-x3_vertx-examples","","vertx",r"\b\w*[rR]outer\w*\.(?:get|post|put|delete|patch|route)\(\s*\"/[^\"]*\"",(".java",".kt")),
   ("ratpack_example-books","","ratpack",r"\b\w*[cC]hain\w*\s*\.(?:get|post|put|delete|patch)\(",(".java",)),
   ("helidon-io_helidon","webserver","helidon",r"\b\w*(?:[rR]ules|[rR]outing|[rR]outer|[bB]uilder)\w*\s*\.(?:get|post|put|delete|patch)\(\s*\"/[^\"]*\"",(".java",)),
   ("NancyFx_Nancy","samples","nancy",r"^\s*(?:Get|Post|Put|Delete|Patch)\(\s*\"/[^\"]*\"",(".cs",)),
   ("phalcon_rest-api","","phalcon",r"\$app->(?:get|post|put|delete|patch)\(\s*['\"]/[^'\"]*['\"]",(".php",)),
   ("flightphp_core","","flight",r"Flight::route\(\s*['\"][^'\"]*['\"]",(".php",)),
   ("bcosca_fatfree-core","","fatfree",r"\$f3->route\(\s*['\"][^'\"]*['\"]",(".php",)),
   ("perwendel_spark","","spark",r"^\s*(?:Spark\.)?(?:get|post|put|delete|patch)\(\s*\"/[^\"]*\"",(".java",)),
   ("jooby-project_jooby","","jooby",r"^\s*(?:get|post|put|delete|patch)\(\s*\"/[^\"]*\"",(".java",".kt")),
   ("balderdashy_sails-docs","","sails",r"['\"](?:GET|POST|PUT|DELETE|PATCH)\s+/[^'\"]*['\"]\s*:",(".js",".md"))]
T+=[("FastEndpoints_FastEndpoints","","fastendpoints",r"^\s*(?:Get|Post|Put|Delete|Patch)\(\"/[^\"]*\"",(".cs",)),
   ("gotham-rs_gotham","","gotham",r"\broute\.(?:get|post|put|delete|patch)\(\"/[^\"]*\"",(".rs",)),
   ("iron_router","","iron",r"\brouter\.(?:get|post|put|delete|patch)\(\"/[^\"]*\"",(".rs",)),
   ("beego_beego-example","","beego",r"(?:beego|web)\.(?:Get|Post|Put|Delete|Router)\(\"/[^\"]*\"",(".go",)),
   ("loopbackio_loopback-next","","loopback",r"^\s*@(?:get|post|put|patch|del)\(\s*['\"]/[^'\"]*['\"]",(".ts",)),
   ("lukeautry_tsoa","","tsoa",r"^\s*@(?:Get|Post|Put|Patch|Delete)\(",(".ts",)),
   ("typestack_routing-controllers","","routing-controllers",r"^\s*@(?:Get|Post|Put|Patch|Delete)\(",(".ts",)),
   ("elixir-plug_plug","","plug",r"^\s*(?:get|post|put|patch|delete)\s+\"/",(".ex",".exs")),
   ("spring-projects_spring-framework","spring-webflux/src","spring_functional",r"\.(?:GET|POST|PUT|DELETE|PATCH)\(\"/[^\"]*\"",(".java",".kt")),
   ("withastro_astro","packages/astro/test/fixtures","astro",r"^export\s+(?:const|async function|function)\s+(?:GET|POST|PUT|PATCH|DELETE)\b",(".ts",".js",".mjs")),
   ("remix-run_indie-stack","","remix",r"^export\s+(?:async\s+)?function\s+(?:loader|action)\b",(".ts",".tsx"))]
T+=[("yhirose_cpp-httplib","","cpp_httplib",r"\bsvr\w*\s*(?:\.|->)\s*(?:Get|Post|Put|Delete|Patch|Options)\s*\(\s*(?:R)?\"/",(".cpp",".cc",".h",".hpp")),
   ("CrowCpp_Crow","","crow",r"CROW_ROUTE\s*\(",(".cpp",".cc",".h",".hpp")),
   ("oatpp_example-crud","","oatpp",r"\bENDPOINT(?:_ASYNC)?\s*\(\s*\"",(".cpp",".hpp")),
   ("drogonframework_drogon","","drogon",r"\b(?:ADD_METHOD_TO|METHOD_ADD|ADD_METHOD_VIA_REGEX)\s*\(",(".cpp",".cc",".h")),
   ("pistacheio_pistache","","pistache",r"\bRoutes\s*::\s*(?:Get|Post|Put|Delete|Patch|Options)\s*\(",(".cpp",".cc",".h")),
   ("scalatra_scalatra","","scalatra",r"^\s*(?:get|post|put|delete|patch|options|head)\s*\(\s*\"[^\"]*\"\s*\)\s*\{",(".scala",)),
   ("apache_pekko-http","","akka_http",r"^\s*(?:get|post|put|delete|patch)\s*\{",(".scala",)),
   ("dart-lang_shelf","","shelf_router",r"\b\w*[rR]outer\w*\s*\.\s*(?:get|post|put|delete|patch|head|options|all)\s*\(\s*['\"]",(".dart",)),
   ("revel_examples","","revel",r"^(?:GET|POST|PUT|DELETE|PATCH)\s+/",("",)),
   ("leafsphp_leaf","","leaf",r"app\(\)->(?:get|post|put|delete|patch)\(",(".php",)),
   ("n0nag0n_fatfree-devtools","","fatfree",r"^\s*(?:GET|POST|PUT|DELETE)(?:\|\w+)*\s+/",(".ini",))]
T+=[("mojolicious_mojo","","mojolicious",r"^\s*(?:get|post|put|del|patch|options|any)\s+(?:\[[^\]]*\]\s*=>\s*)?['\"]/",(".pl",".pm",".t")),
   ("PerlDancer_Dancer2","","dancer",r"^\s*(?:get|post|put|del|patch|options|any)\s+['\"]/",(".pl",".pm",".t")),
   ("kemalcr_kemal","","kemal",r"^\s*(?:get|post|put|delete|patch|options|ws)\s+\(?\"/",(".cr",)),
   ("planety_prologue","","prologue",r"\.\s*(?:get|post|put|delete|patch|options|head)\s*\(\s*\"/|\.\s*addRoute\s*\(\s*\"/",(".nim",)),
   ("dom96_jester","","jester",r"^\s*(?:get|post|put|delete|patch|options|head)\s+\"/[^\"]*\"\s*:",(".nim",)),
   ("OxygenFramework_Oxygen.jl","","oxygen",r"^\s*@(?:get|post|put|delete|patch|options|head)\s+\"/|^\s*@route\s+\[",(".jl",)),
   ("GenieFramework_Genie.jl","","genie",r"\broute\s*\(\s*\"/",(".jl",)),
   ("rstudio_plumber","","plumber",r"^#[*']\s*@(?:get|post|put|delete|patch|head|options)\s+/",(".r",)),
   ("scotty-web_scotty","","scotty",r"^\s*(?:get|post|put|delete|patch|options)\s+\"/",(".hs",)),
   ("aantron_dream","","dream",r"Dream\.(?:get|post|put|delete|patch|options|head|any)\s+\"/",(".ml",)),
   ("ninenines_cowboy","","cowboy",r"\{\s*\"/[^\"]*\"\s*,\s*\w+\s*,",(".erl",)),
   ("weavejester_compojure","","compojure",r"\(\s*(?:GET|POST|PUT|DELETE|PATCH|OPTIONS|HEAD|ANY)\s+\"/",(".clj",)),
   ("leafo_lapis","","lapis",r"\b\w+\s*:\s*(?:get|post|put|delete|patch|options|match)\s*\(\s*(?:[\"'][\w.]+[\"']\s*,\s*)?[\"']/",(".lua",".moon")),
   ("karlseguin_http.zig","","httpz",r"\b\w+\.(?:get|post|put|delete|patch|options|head|all)\(\s*\"/",(".zig",))]
T+=[("cesanta_mongoose","","mongoose",r'mg_match\(\s*\w+\s*(?:->|\.)\s*uri\s*,\s*mg_str\(\s*"/',(".c",)),
   ("perl-catalyst_catalyst-runtime","","catalyst",r"^\s*sub\s+\w+\s*:\s*(?:Path|Local|Global|Chained)\b",(".pm",".t")),
   ("haskell-servant_servant","","servant",r":>\s*(?:Get|Post|Put|Delete|Patch)\b",(".hs",))]
T+=[("SWI-Prolog_swipl-devel","","swi_prolog",r"^\s*:-\s*http_handler\(",(".pl",)),
   ("HashLoad_horse","","horse",r"THorse\s*\.\s*(?:Get|Post|Put|Delete|Patch|Head|All)\s*\(\s*'",(".pas",".dpr",".lpr")),
   ("AdaCore_aws","","ada_aws",r"Dispatchers\s*\.\s*URI\s*\.\s*Register(?:_Regexp)?\s*\(",(".adb",)),
   ("alexandreomiranda_VBNetWebAPI","","aspnet_vb",r"<\s*Http(?:Get|Post|Put|Delete|Patch)\b",(".vb",))]
T+=[("agrafix_Spock","","spock",r'^\s*(?:get|post|put|delete|patch)\s+(?:\(|"|root)',(".hs",)),
   ("jetzig-framework_jetzig","","jetzig",r"^pub\s+fn\s+(?:index|get|new|edit|post|put|patch|delete)\s*\(",(".zig",)),
   ("cztomsik_tokamak","","tokamak",r'\.\s*(?:get|post|put|delete|patch)\s*\(\s*"/',(".zig",)),
   ("TinyMission_kara","","kara",r'@(?:Get|Post|Put|Delete)\(\s*"/',(".kt",)),
   ("xitrum-framework_xitrum","","xitrum",r'@(?:GET|POST|PUT|DELETE|PATCH)\(\s*"',(".scala",)),
   ("cutelyst_cutelyst","","cutelyst",r"C_ATTR\(",(".h",".cpp")),
   ("coast-framework_coast","","coast",r'\[\s*:(?:get|post|put|delete|patch)\s+"/',(".clj",".cljc")),
   ("Kelp-framework_Kelp","","kelp",r"(?:add_route|->\s*add)\s*\(\s*(?:\[\s*\w+\s*=>\s*)?['\"]/",(".pm",".t",".pl")),
   ("oxidizing_sihl","","sihl",r'Sihl\.Web\.(?:get|post|put|delete|patch|options|head|all)\s+"',(".ml",))]
# Luya modules (`public $urlRules`): news to account were read while writing the reader; cms, errorapi and posts were scored once before reading
T+=[(d,"","yii_url_rules",r"^\s*(?:\[\s*'pattern'\s*=>|'[^']*'\s*=>\s*'[\w-]+/[^']*',?\s*$)",(".php",)) for d in (
    "luyadev_luya-module-news","luyadev_luya-module-payment","luyadev_luya-module-crawler","luyadev_luya-module-gallery",
    "luyadev_luya-module-account","luyadev_luya-module-cms","luyadev_luya-module-errorapi","denyadzi_luya-module-posts")]
# webman apps (config/route.php, and route files a group requires): Tinywan, krissss and wolf-leo were read while writing the
# require-mount reader; m-moments, putyy/blog and swiftadmin were scored once before reading any misses
T+=[(d,"","webman",r"\bRoute::(?:get|post|put|delete|patch|head|options|any)\(",(".php",)) for d in (
    "Tinywan_webman-admin","krissss_webman-basic","wolf-leo_webman-blog","kingwrcy_m-moments","putyy_blog","meystack_swiftadmin")]
# ThinkPHP apps (route/*.php, app/<name>/route/*.php): think-vue-admin-api, ApiAdmin and thinkphp5-restfulapi were read while
# writing the reader; the other seven were scored once before reading any misses. One `Route::resource` line registers up to seven
# routes. Tigshop's PHP backend is its `php` folder (thinkphp_client_calls.py scores it against the calls of its admin client)
T+=[(d,sub,"thinkphp",r"\bRoute::(?:get|post|put|delete|patch|head|options|any|rule|resource|view|redirect)\(",(".php",)) for d,sub in (
    ("surest-sky_think-vue-admin-api",""),("Zhao-github_ApiAdmin",""),("Leslin_thinkphp5-restfulapi",""),("yupoxiong_BearAdmin",""),
    ("zhongshaofa_easyadmin",""),("tigshop_Tigshop","php"),("guaosi_tp5-newsapp",""),
    ("jshensh_Shanghai_2022_LOCKDOWN_Community_Delivery_System",""),("liushoukun_dawn-api-demo",""),("bbgithub_ledger",""))]
# go-zero services (`rest.Route` literals, which goctl writes from the `.api` file): zero-examples and go-zero-mall were read while writing
# the reader; the other eight were scored once against their `.api` files (go_zero_api_spec.py) before any of their code was read
T+=[(d,"","go_zero",r"^\s*Path:\s*[\"`]",(".go",)) for d in (
    "zeromicro_zero-examples","nivin-studio_go-zero-mall","Mikaelemmmm_go-zero-looklook","suyuan32_simple-admin-core","feihua_zero-admin",
    "jackluo2012_datacenter","zhoushuguang_lebron","zhoushuguang_beyond","unitedrhino_things","cherish-chat_xxim-server")]
# Loco (`Routes::new().prefix("/api/x").add("/y", get(h))`): loco-rs/loco was read while writing the rule; the other fifteen were scored once
# before any of their code was read. The grep counts `.add("/path", verb(` calls, whatever prefix they sit under.
T+=[(d,"","loco",r"\.add\(\s*\"[^\"]*\"\s*,\s*(?:get|post|put|delete|patch)\(",(".rs",)) for d in (
    "loco-rs_loco","Zesuperaker_muy-loco-admin","dsegovia90_loco_nuxt_template","gilcierweb_app-loco-nuxt","sZeta99_GitCrab","decryphe_minventar",
    "henno_palgagraafik-loco","Fomiller_loco-guide","Rudo2204_northwind-loco-svelte","mateusfg7_blog.rs","MonkeyDLabs_insane","newmizanur_braindrop",
    "enieber_encurta-ai","hansalves_loco-poc-2fa","Ellops_telemetry-gateway","jhayonline_Founder-Scroll-Backend")]
# Hyperf (`Router::get(..)` in config/routes.php, and `Controller` / `AutoController` classes with `GetMapping` .. annotations, as attributes or
# in docblocks): hyperf-chat, hyperf-ddz and hyperf-api were read while writing the reader; the other nine were scored once before any of their
# code was read. The grep counts declaration lines (a route call or a mapping annotation); one can register several methods, and an
# AutoController method has none. hyperf_declarations.py compares them line by line
T+=[(d,"","hyperf",r"\bRouter::(?:addRoute|get|post|put|delete|patch|head)\s*\(|(?:#\[|@)(?:Request|Get|Post|Put|Patch|Delete)Mapping\b",(".php",)) for d in (
    "AuroraYolo_hyperf-chat","jxy918_hyperf-ddz","hyperf-cms_hyperf-api","mochat-cloud_mochat","bufanyun_hyperf-iot","penghcheng_hyperf-admin",
    "Double-Jin_jin-microservices","kvnZero_hyperf-APIJSON","zhlhuang_hcms","AdmUU_Admin.IM","hyperf-admin_hyperf-admin","mineadmin_MineAdmin")]
# Huma (`huma.Get(api, "/x", h)`, `huma.Register(api, huma.Operation{Method: ..., Path: ...}, h)`, and `huma.NewGroup`):
# danielgtaylor/huma (examples/) was read while writing the reader; Tusk, notdawa and huma-demo were scored once before reading any misses.
T+=[(d,sub,"huma",r"\bhuma\.(?:Get|Post|Put|Delete|Patch|Head|Options|Register)\s*\(",(".go",)) for d,sub in (
    ("danielgtaylor_huma","examples"),("codetheuri_Tusk",""),("karbowiak_notdawa",""),("jellydn_huma-demo",""))]
only=set(sys.argv[1:])
for d,sub,fw,rx,suf in T:
    if only and fw not in only: continue
    root=R/d/sub
    if not root.exists(): print(f"{fw:9s} (missing {d}/{sub})"); continue
    naive=0
    for f in root.rglob("*"):
        if f.suffix in suf and f.is_file() and not any(p in ("node_modules","target","vendor") for p in f.parts):
            try:
                naive += len(re.findall(rx, f.read_text(errors="ignore"), re.M))
            except (OSError, re.error):
                continue  # an unreadable file is not part of the count
    t=time.time(); eps=map_api_endpoints(root)["endpoints"]; dt=time.time()-t
    mine=[e for e in eps if e["framework"]==fw]
    if fw=="sails": naive=sum(len(re.findall(rx,(R/d/"config/routes.js").read_text(errors="ignore"),re.M)) for _ in [0]) if (R/d/"config/routes.js").exists() else naive
    c=Counter(e["framework"] for e in eps)
    print(f"{fw:9s} rule-found={len(mine):4d} naive-grep={naive:4d} unresolved={sum(e['unresolved'] for e in mine):3d} others={dict(c.most_common(3))} {dt:.1f}s sample={[ (e['method'],e['path']) for e in mine[:3]]}")
