module example.test/app

go 1.22

// ruleid-next-line: go-local-replacement-dependency
replace example.test/private => ../private-module
// ok: go-local-replacement-dependency
replace example.test/lib => example.org/lib v1.2.3
