function sameFile(leftPath, rightPath) {
  return leftPath === rightPath; // ruleid: javascript-case-sensitive-path-compare
}

function sameLabel(left, right) {
  return left === right;
}

function sameRoute(item, excludedRoute) {
  return item.path === excludedRoute.path; // ok: javascript-case-sensitive-path-compare
}
