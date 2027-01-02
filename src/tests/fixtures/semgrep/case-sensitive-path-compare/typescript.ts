function sameFile(leftPath: string, rightPath: string): boolean {
  return leftPath === rightPath; // ruleid: javascript-case-sensitive-path-compare
}

function sameLabel(left: string, right: string): boolean {
  return left === right;
}

function sameRoute(item: Route, excludedRoute: Route): boolean {
  return item.path === excludedRoute.path; // ok: javascript-case-sensitive-path-compare
}
