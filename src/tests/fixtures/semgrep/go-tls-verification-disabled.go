package example

import "crypto/tls"

var insecure = &tls.Config{InsecureSkipVerify: true} // ruleid: go-tls-verification-disabled
var secure = &tls.Config{InsecureSkipVerify: false} // ok: go-tls-verification-disabled
