# Call-edge results

Precision is over edges the oracle judged; recall over the oracle's in-repo targets. `fresh` repos were scored once, before anything was tuned on them.

## python

| repo | role | precision | recall | edges | external | unresolved |
|---|---|---|---|---|---|---|
| httpx | dev | 1.000 | 0.932 | 1937 | 1084 | 1017 |
| click | dev | 1.000 | 0.927 | 2780 | 1307 | 1937 |
| requests | dev | 1.000 | 0.967 | 1021 | 702 | 787 |
| flask | dev | 1.000 | 0.880 | 977 | 876 | 1868 |
| pluggy | dev | 1.000 | 0.925 | 764 | 403 | 566 |
| typer | held | 1.000 | 0.547 | 1503 | 2099 | 2008 |
| attrs | held | 0.998 | 0.636 | 1354 | 957 | 1484 |
| rich | held | 1.000 | 0.913 | 4327 | 1917 | 1707 |
| jinja | fresh | 1.000 | 0.876 | 2453 | 1334 | 2122 |
| itsdangerous | fresh | 1.000 | 0.871 | 122 | 89 | 124 |
| tqdm | fresh | 1.000 | 0.732 | 766 | 887 | 1173 |

## go

| repo | role | precision | recall | edges | external | unresolved |
|---|---|---|---|---|---|---|
| cobra | dev | 1.000 | 0.958 | 2115 | 929 | 1386 |
| chi | dev | 1.000 | 0.985 | 1506 | 995 | 1635 |
| gin | dev | 1.000 | 0.915 | 3345 | 3863 | 2242 |
| viper | dev | 1.000 | 0.972 | 1067 | 912 | 401 |
| zap | dev | 1.000 | 0.901 | 3314 | 1503 | 1943 |
| gitleaks | held | 1.000 | 0.849 | 1989 | 1123 | 1331 |
| fzf | held | 1.000 | 0.922 | 3153 | 2442 | 3539 |
| cli | held | 1.000 | 0.934 | 2762 | 2551 | 2023 |
| logrus | fresh | 1.000 | 0.785 | 964 | 857 | 1034 |
| testify | fresh | 1.000 | 0.848 | 4951 | 2112 | 3382 |
| mux | fresh | 1.000 | 0.953 | 1216 | 470 | 606 |

## typescript

| repo | role | precision | recall | edges | external | unresolved |
|---|---|---|---|---|---|---|
| ky | dev | 1.000 | 0.934 | 1568 | 1670 | 11363 |
| hono | dev | 1.000 | 0.754 | 8395 | 2231 | 35476 |
| zod | dev | 1.000 | 0.790 | 20677 | 20164 | 14846 |
| commander.js | held | 1.000 | 0.742 | 3884 | 2975 | 3323 |
| fastify | held | 1.000 | 0.535 | 608 | 2680 | 33397 |
| axios | held | 1.000 | 0.959 | 3005 | 7959 | 9157 |
| redux | fresh | 1.000 | 0.804 | 500 | 211 | 2092 |
| uuid | fresh | 1.000 | 1.000 | 319 | 426 | 624 |
| turndown | fresh | 1.000 | 0.812 | 120 | 6 | 339 |

## java

| repo | role | precision | recall | edges | external | unresolved |
|---|---|---|---|---|---|---|
| gson | dev | 1.000 | 0.665 | 7981 | 2501 | 12359 |
| jsoup | dev | 1.000 | 0.840 | 19778 | 3446 | 11838 |
| javapoet | dev | 1.000 | 0.646 | 2620 | 711 | 2635 |
| commons-cli | held | 0.995 | 0.747 | 4433 | 1822 | 3499 |
| commons-codec | held | 1.000 | 0.638 | 5690 | 2691 | 8779 |
| commons-csv | held | 1.000 | 0.774 | 3348 | 1219 | 3462 |
| jackson-core | fresh | 1.000 | 0.895 | 26848 | 2818 | 10816 |
| commons-io | fresh | 1.000 | 0.683 | 14381 | 10805 | 22498 |
| commons-collections | fresh | 0.999 | 0.829 | 17899 | 10046 | 15494 |

## rust

| repo | role | precision | recall | edges | external | unresolved |
|---|---|---|---|---|---|---|
| fd | dev | 1.000 | 0.890 | 738 | 380 | 1977 |
| mini-redis | dev | 0.996 | 0.892 | 248 | 168 | 570 |
| ripgrep | dev | 1.000 | 0.769 | 5741 | 1426 | 7120 |
| bat | dev | 1.000 | 0.900 | 1381 | 744 | 5829 |
| anyhow | fresh | 1.000 | 0.799 | 283 | 175 | 256 |
| log | fresh | 1.000 | 0.623 | 265 | 102 | 392 |
| hyperfine | fresh | 1.000 | 0.538 | 459 | 255 | 2149 |

## c

| repo | role | precision | recall | edges | external | unresolved |
|---|---|---|---|---|---|---|
| lua | dev | 1.000 | 0.762 | 3596 | 382 | 4673 |
| cJSON | dev | 1.000 | 0.314 | 1547 | 329 | 2161 |
| zlib | dev | 1.000 | 0.423 | 600 | 1203 | 1036 |
| sds | fresh | 1.000 | 0.615 | 137 | 90 | 132 |
| inih | fresh | 1.000 | 0.543 | 30 | 85 | 25 |
| parson | fresh | 1.000 | 0.458 | 365 | 113 | 93 |

## cpp

| repo | role | precision | recall | edges | external | unresolved |
|---|---|---|---|---|---|---|
| fmt | dev | 0.995 | 0.273 | 1966 | 0 | 13523 |
| spdlog | dev | 1.000 | 0.852 | 643 | 0 | 2455 |
| CLI11 | dev | 0.971 | 0.311 | 200 | 0 | 4257 |
| cxxopts | dev | 0.995 | 0.524 | 1007 | 0 | 2452 |

## kotlin

| repo | role | precision | recall | edges | external | unresolved |
|---|---|---|---|---|---|---|
| clikt | dev | 0.996 | 0.144 | 526 | 0 | 4474 |
| kotlinx-cli | dev | 1.000 | 0.379 | 144 | 0 | 470 |
| mordant | dev | 0.936 | 0.441 | 2117 | 0 | 6825 |
| kotlinpoet | dev | 0.957 | 0.179 | 1485 | 0 | 14954 |
| kotlin-logging | dev | 0.916 | 0.469 | 252 | 0 | 1262 |

## swift

| repo | role | precision | recall | edges | external | unresolved |
|---|---|---|---|---|---|---|
| swift-log | dev | 0.998 | 0.318 | 520 | 0 | 1300 |
| swift-argument-parser | dev | 0.992 | 0.301 | 819 | 0 | 2538 |
| Alamofire | dev | 0.984 | 0.456 | 2639 | 0 | 9537 |
| SwiftyJSON | dev | 1.000 | 0.441 | 337 | 0 | 1223 |
| KeychainAccess | dev | 1.000 | 0.069 | 776 | 0 | 2244 |

## csharp

| repo | role | precision | recall | edges | external | unresolved |
|---|---|---|---|---|---|---|
| FluentValidation | dev | 1.000 | 0.458 | 3327 | 362 | 5106 |
| Polly | dev | 0.991 | 0.715 | 5218 | 4311 | 24156 |
| Humanizer | dev | 1.000 | 0.552 | 7114 | 2804 | 14721 |
| AutoMapper | held | 1.000 | 0.888 | 4610 | 1900 | 10768 |
| serilog | held | 1.000 | 0.375 | 964 | 744 | 3618 |
| Newtonsoft.Json | held | 0.999 | 0.735 | 14374 | 3426 | 24995 |
| Dapper | fresh | 0.995 | 0.635 | 1851 | 1680 | 4461 |
| MediatR | fresh | 1.000 | 0.651 | 709 | 785 | 2736 |
| GuardClauses | fresh | 1.000 | 0.373 | 265 | 51 | 1663 |

