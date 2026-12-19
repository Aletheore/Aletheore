// Ground truth for Go call edges from the Go type checker.
// usage: go_oracle <repo-dir> <out.json>
// Emits one record per call expression whose callee is a function or method declared inside the repo.
package main

import (
	"encoding/json"
	"fmt"
	"go/ast"
	"go/token"
	"go/types"
	"os"
	"path/filepath"
	"strings"

	"golang.org/x/tools/go/packages"
)

type Site struct {
	File       string `json:"file"`
	Line       int    `json:"line"`
	Col        int    `json:"col"`
	CalleeFile string `json:"callee_file"`
	CalleeLine int    `json:"callee_line"`
	Name       string `json:"name"`
	Recv       string `json:"recv"`
}

func main() {
	repo, _ := filepath.Abs(os.Args[1])
	cfg := &packages.Config{
		Mode:  packages.NeedName | packages.NeedFiles | packages.NeedSyntax | packages.NeedTypes | packages.NeedTypesInfo | packages.NeedImports | packages.NeedDeps,
		Dir:   repo,
		Tests: true,
	}
	pkgs, err := packages.Load(cfg, "./...")
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	seen := map[string]bool{}
	var out []Site
	for _, pkg := range pkgs {
		for _, file := range pkg.Syntax {
			fpos := pkg.Fset.Position(file.Pos())
			if !strings.HasPrefix(fpos.Filename, repo+"/") {
				continue
			}
			ast.Inspect(file, func(n ast.Node) bool {
				call, ok := n.(*ast.CallExpr)
				if !ok {
					return true
				}
				var ident *ast.Ident
				switch fn := call.Fun.(type) {
				case *ast.Ident:
					ident = fn
				case *ast.SelectorExpr:
					ident = fn.Sel
				case *ast.IndexExpr:
					if id, ok := fn.X.(*ast.Ident); ok {
						ident = id
					} else if sel, ok := fn.X.(*ast.SelectorExpr); ok {
						ident = sel.Sel
					}
				}
				if ident == nil {
					return true
				}
				obj := pkg.TypesInfo.Uses[ident]
				fnObj, ok := obj.(*types.Func)
				if !ok {
					return true
				}
				fnObj = fnObj.Origin()
				dpos := pkg.Fset.Position(fnObj.Pos())
				if !strings.HasPrefix(dpos.Filename, repo+"/") {
					return true
				}
				cpos := pkg.Fset.Position(ident.Pos())
				rel, _ := filepath.Rel(repo, cpos.Filename)
				drel, _ := filepath.Rel(repo, dpos.Filename)
				key := fmt.Sprintf("%s:%d:%d:%s:%d", rel, cpos.Line, cpos.Column, drel, dpos.Line)
				if seen[key] {
					return true
				}
				seen[key] = true
				recv := ""
				if sig, ok := fnObj.Type().(*types.Signature); ok && sig.Recv() != nil {
					t := sig.Recv().Type()
					if p, ok := t.(*types.Pointer); ok {
						t = p.Elem()
					}
					if named, ok := t.(*types.Named); ok {
						recv = named.Obj().Name()
					} else {
						recv = "?"
					}
				}
				out = append(out, Site{rel, cpos.Line, cpos.Column - 1, drel, dpos.Line, fnObj.Name(), recv})
				return true
			})
		}
	}
	_ = token.NoPos
	data, _ := json.Marshal(out)
	os.WriteFile(os.Args[2], data, 0644)
	fmt.Println(len(out), "in-repo call edges")
}
