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

