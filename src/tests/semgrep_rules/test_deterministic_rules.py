"""Real-Semgrep fixtures for deterministic Python correctness rules."""

import fnmatch
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
from aletheore.static_analysis.taint_models import materialize_semgrep_rules

ROOT = Path(__file__).resolve().parents[2]
RULES = ROOT / "aletheore" / "static_analysis" / "semgrep_rules"
FIXTURES = ROOT / "tests" / "fixtures" / "semgrep"
AUDITED_SECURITY_RULE_PATTERNS = (
    "path-traversal-*",
    "*-archive-path-traversal",
    "java-zip4j-extraction-path-*",
    "ssrf-*",
    "header-log-injection-*",
    "sql-injection-*",
    "*-nosql-injection",
    "*-ldap-injection",
    "*-xpath-injection",
    "*-jndi-injection",
    "*xml*entity*enabled",
    "*-xss-taint",
    "raw-html-output",
    "thymeleaf-unescaped-output",
    "*command-injection*",
    "regex-catastrophic-backtracking",
    "*toctou-path-hint",
    "c-buffer-overflow-taint",
    "c-unbounded-scanf-string",
    "c-memory-unsafe-copy-taint",
    "c-format-string-taint",
    "c-unsafe-gets",
    "c-use-after-free-hint",
    "cpp-use-after-free-hint",
    "cookie-flags-missing-hint",
    "java-cookie-flags-unset-hint",
    "csp-weak-policy",
    "session-cookie-insecure-setting",
    "jwt-inline-claims-missing-expiry-hint",
    "x-frame-options-protection-disabled",
    "java-saml-signature-validation-disabled",
    "go-saml-signature-validation-disabled",
    "javascript-saml-inresponse-to-disabled",
    "trojan-source-control-character",
    "world-writable-permissions",
    "bind-all-interfaces",
    "sensitive-value-in-logs",
    "unbounded-request-stream-read",
    "ruby-unbounded-request-stream-read",
    "csharp-unbounded-request-stream-read",
    "unbounded-archive-extraction",
    "github-event-script-injection",
    "github-self-hosted-runner-on-pr",
    "github-cache-shared-across-trust-boundaries",
    "github-actions-secret-in-command",
    "github-workflow-write-all-permissions",
    "github-workflow-missing-permissions",
    "github-artifact-download-and-execute",
    "github-pull-request-target-head-checkout",
    "request-size-limit-not-obvious",
    "unsafe-archive-member-name",
    "python-follow-symlinks",
    "java-follow-symlinks",
    "python-check-then-use-race",
    "go-check-then-use-race",
    "c-check-then-use-race",
    "javascript-toctou-path-hint",
    "java-toctou-path-hint",
    "php-toctou-path-hint",
    "ruby-toctou-path-hint",
    "csharp-toctou-path-hint",
    "rust-toctou-path-hint",
    "kotlin-toctou-path-hint",
    "swift-toctou-path-hint",
    "infrastructure-public-or-unencrypted-resource",
    "c-predictable-temp-file",
    "java-unsafe-deserialization",
    "java-jackson-polymorphic-deserialization",
    "csharp-jsonnet-unsafe-typenamehandling",
    "csharp-tls-verification-disabled",
    "rust-tls-hostname-boolean-inversion-hint",
    "swift-tls-verification-disabled",
    "java-tls-verification-disabled",
    "java-trust-all-x509-manager",
    "go-manual-symlink-walk",
    "vscode-folder-open-task",
    "shell-predictable-temp-file",
    "infrastructure-default-credential",
    "ruby-constantize-request",
    "kotlin-object-input-stream-untrusted",
    "python-predictable-temp-file",
    "c-tls-verification-disabled",
    "agent-instruction-hidden-content",
    "mcp-risky-server-command",
    "agent-config-hooks",
    "tooling-dotfile-override",
    "git-config-code-execution",
    "devcontainer-lifecycle-command",
    "envrc-remote-code-execution",
    "npm-install-time-script",
    "python-setup-install-command",
    "cargo-build-script-command",
    "dockerfile-secret-layer",
    "dockerfile-no-user",
    "dockerfile-remote-code",
    "container-host-access-enabled",
    "ruby-constantize-request",
    "kubernetes-privilege-escalation-enabled",
    "kubernetes-container-runs-as-root",
    "kubernetes-seccomp-unconfined",
    "kubernetes-service-account-token-automount",
    "kubernetes-container-missing-resource-limits",
    "kubernetes-container-missing-health-probe",
    "graphql-complexity-limit-not-obvious",
    "jwt-*",
    "weak-crypto-*",
)
CASES = [
    ("python-mutate-dict-while-iterating", "python-mutate-dict-while-iterating.py"),
    ("python-mutate-set-while-iterating", "python-mutate-set-while-iterating.py"),
    ("kotlin-object-input-stream-untrusted", "kotlin-object-input-stream-untrusted.kt"),
    ("ruby-constantize-request", "ruby-constantize-request.rb"),
    ("thymeleaf-unescaped-output", "xss/templates/messages.html"),
    ("path-traversal-python-hint", "path-traversal/python.py"),
    ("path-traversal-python-hint", "path-traversal/python-route-parameters.py"),
    ("sql-injection-python-hint", "path-traversal/python-route-parameters.py"),
    ("python-command-injection", "path-traversal/python-route-parameters.py"),
    ("ssrf-python-hint", "path-traversal/python-route-parameters.py"),
    ("python-xss-taint", "path-traversal/python-route-parameters.py"),
    ("javascript-xss-taint", "xss/client-sinks.tsx"),
    ("path-traversal-javascript-hint", "path-traversal/javascript.js"),
    ("path-traversal-typescript-hint", "path-traversal/typescript.ts"),
    ("path-traversal-go-hint", "path-traversal/go.go"),
    ("path-traversal-rust-hint", "path-traversal/rust.rs"),
    ("path-traversal-java-hint", "path-traversal/java.java"),
    ("path-traversal-java-hint", "path-traversal/java-servlet-apis.java"),
    ("java-classpath-resource-path-unvalidated-hint", "path-traversal/java-classpath-resource.java"),
    ("path-traversal-kotlin-hint", "path-traversal/kotlin.kt"),
    ("path-traversal-csharp-hint", "aspnet-handler-sources.cs"),
    ("command-injection-csharp-hint", "aspnet-handler-sources.cs"),
    ("ssrf-csharp-hint", "aspnet-handler-sources.cs"),
    ("sql-injection-csharp-hint", "aspnet-handler-sources.cs"),
    ("csharp-xss-taint", "aspnet-handler-sources.cs"),
    ("go-template-html-request", "go-template-html-request-other-package.go"),
    ("go-template-html-request", "go-template-html-request-alias.go"),
    ("python-linear-membership-in-loop", "linear-membership-in-loop/python.py"),
    ("python-quadratic-string-building", "quadratic-string-building/python.py"),
    ("python-unsynchronized-lazy-init", "lazy-init/python-locked.py"),
    ("path-traversal-ruby-hint", "path-traversal/ruby.rb"),
    ("path-traversal-php-hint", "path-traversal/php.php"),
    ("path-traversal-c-hint", "path-traversal/c.c"),
    ("path-traversal-c-format-buffer-hint", "path-traversal/c.c"),
    ("path-traversal-cpp-hint", "path-traversal/cpp.cpp"),
    ("path-traversal-cpp-format-buffer-hint", "path-traversal/cpp.cpp"),
    ("path-traversal-csharp-hint", "path-traversal/csharp.cs"),
    ("path-traversal-swift-hint", "path-traversal/swift.swift"),
    ("path-traversal-swift-hint", "swift-request-body-taint.swift"),
    ("header-log-injection-python-hint", "header-log-injection/python.py"),
    ("header-log-injection-javascript-hint", "header-log-injection/javascript.js"),
    ("header-log-injection-javascript-hint", "ssrf/javascript-test-control.spec.js"),
    ("header-log-injection-javascript-hint", "header-log-injection/safe-wrapped-client.js"),
    ("header-log-injection-typescript-hint", "header-log-injection/typescript.ts"),
    ("header-log-injection-typescript-hint", "ssrf/typescript-test-control.spec.ts"),
    ("header-log-injection-typescript-hint", "header-log-injection/safe-wrapped-client.ts"),
    ("header-log-injection-go-hint", "header-log-injection/go.go"),
    ("header-log-injection-rust-hint", "header-log-injection/rust.rs"),
    ("header-log-injection-java-hint", "header-log-injection/java.java"),
    ("header-log-injection-java-hint", "header-log-injection/java-source-control.java"),
    ("header-log-injection-kotlin-hint", "header-log-injection/kotlin.kt"),
    ("header-log-injection-ruby-hint", "header-log-injection/ruby.rb"),
    ("header-log-injection-php-hint", "header-log-injection/php.php"),
    ("header-log-injection-c-hint", "header-log-injection/c.c"),
    ("header-log-injection-cpp-hint", "header-log-injection/cpp.cpp"),
    ("header-log-injection-csharp-hint", "header-log-injection/csharp.cs"),
    ("header-log-injection-swift-hint", "header-log-injection/swift.swift"),
    ("template-injection-python-hint", "template-injection/python.py"),
    ("template-injection-javascript-hint", "template-injection/javascript.js"),
    ("template-injection-javascript-hint", "template-injection/typescript.ts"),
    ("template-injection-java-hint", "template-injection/java.java"),
    ("template-injection-ruby-hint", "template-injection/ruby.rb"),
    ("debug-mode-enabled-hint", "debug-mode/python.py"),
    ("debug-mode-enabled-hint", "debug-mode/javascript.js"),
    ("debug-mode-enabled-hint", "debug-mode/ruby.rb"),
    ("prototype-pollution-external-keys-hint", "prototype-pollution/javascript.js"),
    ("prototype-pollution-external-keys-hint", "prototype-pollution/typescript.ts"),
    ("mass-assignment-python-hint", "mass-assignment/python.py"),
    ("mass-assignment-javascript-hint", "mass-assignment/javascript.js"),
    ("mass-assignment-javascript-hint", "mass-assignment/typescript.ts"),
    ("mass-assignment-javascript-hint", "mass-assignment/static/asset.js"),
    ("mass-assignment-javascript-hint", "mass-assignment/bundled/asset.umd.js"),
    ("mass-assignment-ruby-hint", "mass-assignment/ruby.rb"),
    ("mass-assignment-java-hint", "mass-assignment/java.java"),
    ("cookie-flags-missing-hint", "cookie-flags/python.py"),
    ("cookie-flags-missing-hint", "cookie-flags/javascript.js"),
    ("cookie-flags-missing-hint", "cookie-flags/typescript.ts"),
    ("cookie-flags-missing-hint", "cookie-flags/go.go"),
    ("cookie-flags-missing-hint", "cookie-flags/rust.rs"),
    ("java-cookie-flags-unset-hint", "cookie-flags/java.java"),
    ("cookie-flags-missing-hint", "cookie-flags/kotlin.kt"),
    ("cookie-flags-missing-hint", "cookie-flags/ruby.rb"),
    ("cookie-flags-missing-hint", "cookie-flags/php.php"),
    ("cookie-flags-missing-hint", "cookie-flags/c.c"),
    ("cookie-flags-missing-hint", "cookie-flags/cpp.cpp"),
    ("cookie-flags-missing-hint", "cookie-flags/csharp.cs"),
    ("cookie-flags-missing-hint", "cookie-flags/swift.swift"),
    ("cookie-flags-missing-hint", "cookie-flags/java.java"),
    ("cors-wildcard-with-credentials-hint", "cors/wildcard_credentials.yaml"),
    ("csrf-disabled-python", "csrf/python.py"),
    ("csrf-disabled-ruby", "csrf/ruby.rb"),
    ("csrf-disabled-php", "csrf/php.php"),
    ("csrf-disabled-java", "csrf/java.java"),
    ("ssrf-python-hint", "ssrf/python.py"),
    ("ssrf-javascript-hint", "ssrf/javascript.js"),
    ("ssrf-javascript-hint", "ssrf/javascript-test-control.spec.js"),
    ("ssrf-javascript-hint", "header-log-injection/safe-wrapped-client.js"),
    ("ssrf-typescript-hint", "ssrf/typescript.ts"),
    ("ssrf-typescript-hint", "ssrf/typescript-test-control.spec.ts"),
    ("ssrf-typescript-hint", "header-log-injection/safe-wrapped-client.ts"),
    ("ssrf-go-hint", "ssrf/go.go"),
    ("ssrf-rust-hint", "ssrf/rust.rs"),
    ("ssrf-java-hint", "ssrf/java.java"),
    ("ssrf-kotlin-hint", "ssrf/kotlin.kt"),
    ("ssrf-ruby-hint", "ssrf/ruby.rb"),
    ("ssrf-php-hint", "ssrf/php.php"),
    ("ssrf-c-hint", "ssrf/c.c"),
    ("ssrf-cpp-hint", "ssrf/cpp.cpp"),
    ("ssrf-csharp-hint", "ssrf/csharp.cs"),
    ("ssrf-swift-hint", "ssrf/swift.swift"),
    ("ssrf-swift-hint", "swift-request-body-taint.swift"),
    ("open-redirect-python-hint", "open-redirect/python.py"),
    ("open-redirect-javascript-hint", "open-redirect/javascript.js"),
    ("open-redirect-javascript-hint", "open-redirect/typescript.ts"),
    ("open-redirect-ruby-hint", "open-redirect/ruby.rb"),
    ("open-redirect-go-hint", "open-redirect/go.go"),
    ("open-redirect-php-hint", "open-redirect/php.php"),
    ("open-redirect-java-hint", "open-redirect/java.java"),
    ("sql-injection-python-hint", "sql-injection/python.py"),
    ("sql-injection-javascript-hint", "sql-injection/javascript.js"),
    ("sql-injection-typescript-hint", "sql-injection/typescript.ts"),
    ("sql-injection-go-hint", "sql-injection/go.go"),
    ("sql-injection-go-hint", "sql-injection/go-drivers.go"),
    ("sql-injection-go-hint", "sql-injection/go-gin-context.go"),
    ("sql-injection-go-hint", "sql-injection/go-json-body.go"),
    ("sql-injection-rust-hint", "sql-injection/rust.rs"),
    ("sql-injection-rust-hint", "sql-injection/rust-web-frameworks.rs"),
    ("sql-injection-rust-hint", "sql-injection/rust-imported-extractors.rs"),
    ("sql-injection-java-hint", "sql-injection/java.java"),
    ("sql-injection-java-hint", "sql-injection/java-request-dto.java"),
    ("sql-injection-java-hint", "sql-injection/java-overloaded-sinks.java"),
    ("sql-injection-java-hint", "sql-injection/java-servlet-cookie-sources.java"),
    ("sql-injection-java-hint", "sql-injection/java-typed-execute.java"),
    ("sql-injection-java-hint", "sql-injection/java-wrapper-control.java"),
    ("sql-injection-kotlin-hint", "sql-injection/kotlin.kt"),
    ("sql-injection-kotlin-hint", "kotlin-request-body-taint.kt"),
    ("sql-injection-kotlin-hint", "sql-injection/kotlin-request-dto.kt"),
    ("ssrf-kotlin-hint", "kotlin-request-body-taint.kt"),
    ("path-traversal-kotlin-hint", "kotlin-request-body-taint.kt"),
    ("header-log-injection-kotlin-hint", "kotlin-request-body-taint.kt"),
    ("sql-injection-ruby-hint", "sql-injection/ruby.rb"),
    ("sql-injection-php-hint", "sql-injection/php.php"),
    ("sql-injection-php-hint", "sql-injection/php-json-body.php"),
    ("sql-injection-c-hint", "sql-injection/c.c"),
    ("sql-injection-cpp-hint", "sql-injection/cpp.cpp"),
    ("sql-injection-csharp-hint", "sql-injection/csharp.cs"),
    ("sql-injection-csharp-hint", "sql-injection/csharp-request-body.cs"),
    ("sql-injection-swift-hint", "sql-injection/swift.swift"),
    ("sql-injection-swift-hint", "swift-request-body-taint.swift"),
    ("sql-injection-dynamic-sql-execute-immediate-hint", "sql-injection/dynamic-sql.sql"),
    ("sql-injection-dynamic-sql-exec-concat-hint", "sql-injection/dynamic-sql.sql"),
    ("sql-injection-dynamic-sql-prepare-concat-hint", "sql-injection/dynamic-sql.sql"),
    ("money-as-binary-float-hint", "money-as-float/python.py"),
    ("money-as-binary-float-hint", "money-as-float/javascript.js"),
    ("money-as-binary-float-hint", "money-as-float/typescript.ts"),
    ("money-as-binary-float-hint", "money-as-float/go.go"),
    ("money-as-binary-float-hint", "money-as-float/rust.rs"),
    ("money-as-binary-float-hint", "money-as-float/java.java"),
    ("money-as-binary-float-hint", "money-as-float/kotlin.kt"),
    ("money-as-binary-float-hint", "money-as-float/ruby.rb"),
    ("money-as-binary-float-hint", "money-as-float/php.php"),
    ("money-as-binary-float-hint", "money-as-float/c.c"),
    ("money-as-binary-float-hint", "money-as-float/cpp.cpp"),
    ("money-as-binary-float-hint", "money-as-float/csharp.cs"),
    ("money-as-binary-float-hint", "money-as-float/swift.swift"),
    ("github-artifact-download-and-execute", "workflows/github-artifact-download-and-execute.yml"),
    ("github-artifact-download-and-execute", "workflows/github-artifact-download-read-only.yml"),
    ("github-artifact-download-and-execute", "workflows/github-artifact-execute-without-download.yml"),
    ("github-cache-shared-across-trust-boundaries", "workflows/github-cache-shared-trust-boundary.yml"),
    ("github-cache-shared-across-trust-boundaries", "workflows/github-cache-key-includes-pr-identity.yml"),
    ("github-cache-shared-across-trust-boundaries", "workflows/github-cache-without-pull-request-target.yml"),
    ("container-host-access-enabled", "containers/k8s/privileged.yml"),
    ("container-host-access-enabled", "containers/k8s/host-path.yml"),
    ("container-host-access-enabled", "containers/k8s/no-host-access.yml"),
    ("container-host-access-enabled", "containers/k8s/overlays/prod/deployment.yaml"),
    ("container-host-access-enabled", "containers/charts/demo/templates/deployment.yaml"),
    ("kubernetes-privilege-escalation-enabled", "containers/k8s/privilege-escalation.yml"),
    ("kubernetes-privilege-escalation-enabled", "containers/k8s/no-privilege-escalation.yml"),
    ("kubernetes-container-runs-as-root", "containers/k8s/run-as-root.yml"),
    ("kubernetes-container-runs-as-root", "containers/k8s/run-as-nonroot.yml"),
    ("kubernetes-seccomp-unconfined", "containers/k8s/seccomp-unconfined.yml"),
    ("kubernetes-service-account-token-automount", "containers/k8s/service-account-token-automount.yml"),
    ("kubernetes-service-account-token-automount", "containers/k8s/service-account-token-disabled.yml"),
    ("kubernetes-seccomp-unconfined", "containers/k8s/seccomp-runtime-default.yml"),
    ("kubernetes-seccomp-unconfined", "containers/k8s/overlays/prod/deployment.yaml"),
    ("kubernetes-seccomp-unconfined", "containers/charts/demo/templates/deployment.yaml"),
    ("kubernetes-container-runs-as-root", "containers/k8s/overlays/prod/deployment.yaml"),
    ("kubernetes-container-runs-as-root", "containers/charts/demo/templates/deployment.yaml"),
    ("kubernetes-container-missing-resource-limits", "containers/k8s/missing-limits.yml"),
    ("kubernetes-container-missing-resource-limits", "containers/k8s/with-limits.yml"),
    ("kubernetes-container-missing-resource-limits", "containers/k8s/overlays/prod/deployment.yaml"),
    ("kubernetes-container-missing-resource-limits", "containers/charts/demo/templates/deployment.yaml"),
    ("kubernetes-container-missing-health-probe", "containers/k8s/missing-probe.yml"),
    ("kubernetes-container-missing-health-probe", "containers/k8s/with-probe.yml"),
    ("kubernetes-container-missing-health-probe", "containers/k8s/overlays/prod/deployment.yaml"),
    ("kubernetes-container-missing-health-probe", "containers/charts/demo/templates/deployment.yaml"),
    ("infrastructure-default-credential", "containers/k8s/default-credential.yml"),
    ("infrastructure-default-credential", "containers/k8s/secret-reference.yml"),
    ("infrastructure-public-or-unencrypted-resource", "infrastructure/terraform/public-admin-ingress.tf"),
    ("infrastructure-public-or-unencrypted-resource", "infrastructure/terraform/restricted-ingress.tf"),
    ("infrastructure-public-or-unencrypted-resource", "infrastructure/cloud/public-bucket.yaml"),
    ("infrastructure-public-or-unencrypted-resource", "infrastructure/cloud/private-bucket.yaml"),
    ("terraform-state-or-tfvars-file", "infrastructure/terraform/secret.tfvars"),
    ("request-size-limit-not-obvious", "request-limits/python-missing.py"),
    ("request-size-limit-not-obvious", "request-limits/python-configured.py"),
    ("request-size-limit-not-obvious", "request-limits/javascript-missing.js"),
    ("request-size-limit-not-obvious", "request-limits/javascript-configured.js"),
    ("request-size-limit-not-obvious", "request-limits/go-missing.go"),
    ("request-size-limit-not-obvious", "request-limits/go-configured.go"),
    ("request-size-limit-not-obvious", "request-limits/java-missing.java"),
    ("request-size-limit-not-obvious", "request-limits/java-configured.java"),
    ("request-size-limit-not-obvious", "request-limits/python-app-no-body.py"),
    ("graphql-complexity-limit-not-obvious", "graphql-limits/python-missing.py"),
    ("graphql-complexity-limit-not-obvious", "graphql-limits/python-configured.py"),
    ("graphql-complexity-limit-not-obvious", "graphql-limits/javascript-missing.js"),
    ("graphql-complexity-limit-not-obvious", "graphql-limits/javascript-configured.js"),
    ("graphql-complexity-limit-not-obvious", "graphql-limits/go-missing.go"),
    ("graphql-complexity-limit-not-obvious", "graphql-limits/go-configured.go"),
    ("graphql-complexity-limit-not-obvious", "graphql-limits/java-missing.java"),
    ("graphql-complexity-limit-not-obvious", "graphql-limits/java-configured.java"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/python-positive.py"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/python-control.py"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/javascript-positive.js"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/javascript-control.js"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/typescript-positive.ts"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/typescript-control.ts"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/go-positive.go"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/go-control.go"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/rust-positive.rs"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/rust-control.rs"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/java-positive.java"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/java-control.java"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/kotlin-positive.kt"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/kotlin-control.kt"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/ruby-positive.rb"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/ruby-control.rb"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/php-positive.php"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/php-control.php"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/c-positive.c"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/c-control.c"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/cpp-positive.cpp"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/cpp-control.cpp"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/csharp-positive.cs"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/csharp-control.cs"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/swift-positive.swift"),
    ("thread-or-process-spawn-in-loop", "spawn-in-loop/swift-control.swift"),
    ("python-unbounded-recursion", "unbounded-recursion/python-positive.py"),
    ("python-unbounded-recursion", "unbounded-recursion/python-shrinking-string-control.py"),
    ("go-goroutine-without-cancellation", "goroutine-leak/without-cancel.go"),
    ("go-goroutine-without-cancellation", "goroutine-leak/with-context-done.go"),
    ("go-waitgroup-add-after-go", "waitgroup/add-after-launch.go"),
    ("go-waitgroup-add-after-go", "waitgroup/add-before-launch.go"),
    ("go-waitgroup-goroutine-without-done", "waitgroup/missing-done.go"),
    ("go-waitgroup-goroutine-without-done", "waitgroup/with-done.go"),
    ("python-lock-held-across-io", "lock-held-io/python-positive.py"),
    ("python-lock-held-across-io", "lock-held-io/python-control.py"),
    ("go-lock-held-across-io", "lock-held-io/go-positive.go"),
    ("go-lock-held-across-io", "lock-held-io/go-control.go"),
    ("java-lock-held-across-io", "lock-held-io/java-positive.java"),
    ("java-lock-held-across-io", "lock-held-io/java-control.java"),
    ("python-check-then-act-map-update", "check-then-act/python-positive.py"),
    ("python-check-then-act-map-update", "check-then-act/python-locked.py"),
    ("java-check-then-act-map-update", "check-then-act/java-positive.java"),
    ("java-check-then-act-map-update", "check-then-act/java-atomic.java"),
    ("python-unsynchronized-lazy-init", "lazy-init/python-positive.py"),
    ("python-unsynchronized-lazy-init", "lazy-init/python-locked.py"),
    ("java-unsynchronized-lazy-init", "lazy-init/java-positive.java"),
    ("java-unsynchronized-lazy-init", "lazy-init/java-synchronized.java"),
    ("java-unsynchronized-lazy-init", "lazy-init/java-synchronized-method-control.java"),
    ("csharp-unsynchronized-lazy-init", "lazy-init/csharp-positive.cs"),
    ("csharp-unsynchronized-lazy-init", "lazy-init/csharp-locked.cs"),
    ("python-dropped-async-task", "async-task/dropped.py"),
    ("python-dropped-async-task", "async-task/retained.py"),
    ("python-shared-global-mutation", "shared-global/python-positive.py"),
    ("python-shared-global-mutation", "shared-global/python-locked.py"),
    ("javascript-shared-global-mutation", "shared-global/javascript-positive.js"),
    ("javascript-shared-global-mutation", "shared-global/javascript-local.js"),
    ("javascript-shared-global-mutation", "shared-global/typescript-positive.ts"),
    ("javascript-shared-global-mutation", "shared-global/typescript-local.ts"),
    ("go-shared-global-mutation-in-goroutine", "shared-global/go-positive.go"),
    ("go-shared-global-mutation-in-goroutine", "shared-global/go-locked.go"),
    ("go-shared-global-mutation-in-goroutine", "shared-global/go-unrelated-activity.go"),
    ("python-database-query-in-loop", "n-plus-one/python-positive.py"),
    ("python-database-query-in-loop", "n-plus-one/python-control.py"),
    ("javascript-database-query-in-loop", "n-plus-one/javascript-positive.js"),
    ("javascript-database-query-in-loop", "n-plus-one/javascript-control.js"),
    ("javascript-database-query-in-loop", "n-plus-one/typescript-positive.ts"),
    ("javascript-database-query-in-loop", "n-plus-one/typescript-control.ts"),
    ("ruby-database-query-in-loop", "n-plus-one/ruby-positive.rb"),
    ("ruby-database-query-in-loop", "n-plus-one/ruby-control.rb"),
    ("java-database-query-in-loop", "n-plus-one/java-positive.java"),
    ("java-database-query-in-loop", "n-plus-one/java-control.java"),
    ("php-database-query-in-loop", "n-plus-one/php-positive.php"),
    ("php-database-query-in-loop", "n-plus-one/php-control.php"),
    ("sql-select-star", "select-star/python-positive.py"),
    ("sql-select-star", "select-star/python-control.py"),
    ("sql-select-star", "select-star/javascript-positive.js"),
    ("sql-select-star", "select-star/javascript-control.js"),
    ("sql-select-star", "select-star/typescript-positive.ts"),
    ("sql-select-star", "select-star/typescript-control.ts"),
    ("sql-select-star", "select-star/go-positive.go"),
    ("sql-select-star", "select-star/go-control.go"),
    ("sql-select-star", "select-star/rust-positive.rs"),
    ("sql-select-star", "select-star/rust-control.rs"),
    ("sql-select-star", "select-star/java-positive.java"),
    ("sql-select-star", "select-star/java-control.java"),
    ("sql-select-star", "select-star/kotlin-positive.kt"),
    ("sql-select-star", "select-star/kotlin-control.kt"),
    ("sql-select-star", "select-star/ruby-positive.rb"),
    ("sql-select-star", "select-star/ruby-control.rb"),
    ("sql-select-star", "select-star/php-positive.php"),
    ("sql-select-star", "select-star/php-control.php"),
    ("sql-select-star", "select-star/c-positive.c"),
    ("sql-select-star", "select-star/c-control.c"),
    ("sql-select-star", "select-star/cpp-positive.cpp"),
    ("sql-select-star", "select-star/cpp-control.cpp"),
    ("sql-select-star", "select-star/csharp-positive.cs"),
    ("sql-select-star", "select-star/csharp-control.cs"),
    ("sql-select-star", "select-star/swift-positive.swift"),
    ("sql-select-star", "select-star/swift-control.swift"),
    ("sql-select-star", "select-star/sql-positive.sql"),
    ("sql-select-star", "select-star/sql-control.sql"),
    ("sql-select-without-limit", "select-limit/python-positive.py"),
    ("sql-select-without-limit", "select-limit/python-fetchone-safe.py"),
    ("sql-select-without-limit", "select-limit/python-control.py"),
    ("sql-select-without-limit", "select-limit/python-query-property-control.py"),
    ("sql-select-without-limit", "select-limit/python-prose-control.py"),
    ("sql-select-without-limit", "select-limit/javascript-positive.js"),
    ("sql-select-without-limit", "select-limit/javascript-control.js"),
    ("sql-select-without-limit", "select-limit/typescript-positive.ts"),
    ("sql-select-without-limit", "select-limit/typescript-control.ts"),
    ("sql-select-without-limit", "select-limit/go-positive.go"),
    ("sql-select-without-limit", "select-limit/go-control.go"),
    ("sql-select-without-limit", "select-limit/rust-positive.rs"),
    ("sql-select-without-limit", "select-limit/rust-control.rs"),
    ("sql-select-without-limit", "select-limit/java-positive.java"),
    ("sql-select-without-limit", "select-limit/java-control.java"),
    ("sql-select-without-limit", "select-limit/kotlin-positive.kt"),
    ("sql-select-without-limit", "select-limit/kotlin-control.kt"),
    ("sql-select-without-limit", "select-limit/ruby-positive.rb"),
    ("sql-select-without-limit", "select-limit/ruby-control.rb"),
    ("sql-select-without-limit", "select-limit/php-positive.php"),
    ("sql-select-without-limit", "select-limit/php-control.php"),
    ("sql-select-without-limit", "select-limit/c-positive.c"),
    ("sql-select-without-limit", "select-limit/c-control.c"),
    ("sql-select-without-limit", "select-limit/cpp-positive.cpp"),
    ("sql-select-without-limit", "select-limit/cpp-control.cpp"),
    ("sql-select-without-limit", "select-limit/csharp-positive.cs"),
    ("sql-select-without-limit", "select-limit/csharp-control.cs"),
    ("sql-select-without-limit", "select-limit/swift-positive.swift"),
    ("sql-select-without-limit", "select-limit/swift-control.swift"),
    ("sql-select-without-limit-sql", "select-limit/sql-positive.sql"),
    ("sql-select-without-limit-sql", "select-limit/sql-control.sql"),
    ("python-parse-inside-loop", "parse-inside-loop/python-positive.py"),
    ("python-parse-inside-loop", "parse-inside-loop/python-control.py"),
    ("javascript-parse-inside-loop", "parse-inside-loop/javascript-positive.js"),
    ("javascript-parse-inside-loop", "parse-inside-loop/javascript-control.js"),
    ("javascript-parse-inside-loop", "parse-inside-loop/typescript-positive.ts"),
    ("javascript-parse-inside-loop", "parse-inside-loop/typescript-control.ts"),
    ("large-entity-in-message", "message-payload/python-positive.py"),
    ("large-entity-in-message", "message-payload/python-control.py"),
    ("large-entity-in-message", "message-payload/javascript-positive.js"),
    ("large-entity-in-message", "message-payload/javascript-control.js"),
    ("large-entity-in-message", "message-payload/typescript-positive.ts"),
    ("large-entity-in-message", "message-payload/typescript-control.ts"),
    ("large-entity-in-message", "message-payload/go-positive.go"),
    ("large-entity-in-message", "message-payload/go-control.go"),
    ("large-entity-in-message", "message-payload/rust-positive.rs"),
    ("large-entity-in-message", "message-payload/rust-control.rs"),
    ("large-entity-in-message", "message-payload/java-positive.java"),
    ("large-entity-in-message", "message-payload/java-control.java"),
    ("large-entity-in-message", "message-payload/kotlin-positive.kt"),
    ("large-entity-in-message", "message-payload/kotlin-control.kt"),
    ("large-entity-in-message", "message-payload/ruby-positive.rb"),
    ("large-entity-in-message", "message-payload/ruby-control.rb"),
    ("large-entity-in-message", "message-payload/php-positive.php"),
    ("large-entity-in-message", "message-payload/php-control.php"),
    ("large-entity-in-message", "message-payload/c-positive.c"),
    ("large-entity-in-message", "message-payload/c-control.c"),
    ("large-entity-in-message", "message-payload/cpp-positive.cpp"),
    ("large-entity-in-message", "message-payload/cpp-control.cpp"),
    ("large-entity-in-message", "message-payload/csharp-positive.cs"),
    ("large-entity-in-message", "message-payload/csharp-control.cs"),
    ("large-entity-in-message", "message-payload/swift-positive.swift"),
    ("large-entity-in-message", "message-payload/swift-control.swift"),
    ("python-multiple-writes-without-transaction", "multiple-writes/python-positive.py"),
    ("python-multiple-writes-without-transaction", "multiple-writes/python-control.py"),
    ("multiple-writes-without-transaction", "multiple-writes/javascript-positive.js"),
    ("multiple-writes-without-transaction", "multiple-writes/javascript-control.js"),
    ("multiple-writes-without-transaction", "multiple-writes/typescript-positive.ts"),
    ("multiple-writes-without-transaction", "multiple-writes/typescript-control.ts"),
    ("multiple-writes-without-transaction", "multiple-writes/go-positive.go"),
    ("multiple-writes-without-transaction", "multiple-writes/go-control.go"),
    ("multiple-writes-without-transaction", "multiple-writes/rust-positive.rs"),
    ("multiple-writes-without-transaction", "multiple-writes/rust-control.rs"),
    ("multiple-writes-without-transaction", "multiple-writes/java-positive.java"),
    ("multiple-writes-without-transaction", "multiple-writes/java-control.java"),
    ("multiple-writes-without-transaction", "multiple-writes/kotlin-positive.kt"),
    ("multiple-writes-without-transaction", "multiple-writes/kotlin-control.kt"),
    ("multiple-writes-without-transaction", "multiple-writes/ruby-positive.rb"),
    ("multiple-writes-without-transaction", "multiple-writes/ruby-control.rb"),
    ("multiple-writes-without-transaction", "multiple-writes/php-positive.php"),
    ("multiple-writes-without-transaction", "multiple-writes/php-control.php"),
    ("multiple-writes-without-transaction", "multiple-writes/c-positive.c"),
    ("multiple-writes-without-transaction", "multiple-writes/c-control.c"),
    ("multiple-writes-without-transaction", "multiple-writes/cpp-positive.cpp"),
    ("multiple-writes-without-transaction", "multiple-writes/cpp-control.cpp"),
    ("multiple-writes-without-transaction", "multiple-writes/csharp-positive.cs"),
    ("multiple-writes-without-transaction", "multiple-writes/csharp-control.cs"),
    ("multiple-writes-without-transaction", "multiple-writes/swift-positive.swift"),
    ("multiple-writes-without-transaction", "multiple-writes/swift-control.swift"),
    ("python-lazy-relation-in-serializer", "lazy-serializer/python-positive.py"),
    ("python-lazy-relation-in-serializer", "lazy-serializer/python-control.py"),
    ("javascript-lazy-relation-in-serializer", "lazy-serializer/javascript-positive.js"),
    ("javascript-lazy-relation-in-serializer", "lazy-serializer/javascript-control.js"),
    ("javascript-lazy-relation-in-serializer", "lazy-serializer/typescript-positive.ts"),
    ("javascript-lazy-relation-in-serializer", "lazy-serializer/typescript-control.ts"),
    ("ruby-lazy-relation-in-serializer", "lazy-serializer/ruby-positive.rb"),
    ("ruby-lazy-relation-in-serializer", "lazy-serializer/ruby-control.rb"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/python-positive.py"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/python-control.py"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/javascript-positive.js"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/javascript-control.js"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/typescript-positive.ts"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/typescript-control.ts"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/go-positive.go"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/go-control.go"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/rust-positive.rs"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/rust-control.rs"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/java-positive.java"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/java-control.java"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/kotlin-positive.kt"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/kotlin-control.kt"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/ruby-positive.rb"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/ruby-control.rb"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/php-positive.php"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/php-control.php"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/c-positive.c"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/c-control.c"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/cpp-positive.cpp"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/cpp-control.cpp"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/csharp-positive.cs"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/csharp-control.cs"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/swift-positive.swift"),
    ("request-handler-direct-sync-external-call", "request-handler-sync/swift-control.swift"),
    ("python-resource-not-closed", "resource-not-closed/python-positive.py"),
    ("python-resource-not-closed", "resource-not-closed/python-control.py"),
    ("python-resource-not-closed", "resource-not-closed/python-path-open-positive.py"),
    ("python-resource-not-closed", "resource-not-closed/python-path-open-control.py"),
    ("go-resource-not-closed", "resource-not-closed/go-positive.go"),
    ("go-resource-not-closed", "resource-not-closed/go-control.go"),
    ("go-resource-not-closed", "resource-not-closed/go-create-and-dial-positive.go"),
    ("go-resource-not-closed", "resource-not-closed/go-create-and-dial-control.go"),
    ("java-resource-not-closed", "resource-not-closed/java-positive.java"),
    ("java-resource-not-closed", "resource-not-closed/java-control.java"),
    ("java-resource-not-closed", "resource-not-closed/java-socket-positive.java"),
    ("java-resource-not-closed", "resource-not-closed/java-socket-control.java"),
    ("python-request-handler-outbound-call-no-timeout", "request-handler-sync/python-ast-positive.py"),
    ("python-request-handler-outbound-call-no-timeout", "request-handler-sync/python-ast-control.py"),
    ("javascript-request-handler-outbound-call-no-timeout", "request-handler-sync/javascript-ast-positive.js"),
    ("javascript-request-handler-outbound-call-no-timeout", "request-handler-sync/javascript-ast-control.js"),
    ("javascript-request-handler-outbound-call-no-timeout", "request-handler-sync/javascript-helper-control.js"),
    ("javascript-request-handler-outbound-call-no-timeout", "request-handler-sync/typescript-ast-positive.ts"),
    ("javascript-request-handler-outbound-call-no-timeout", "request-handler-sync/typescript-ast-control.ts"),
    ("go-request-handler-outbound-call-no-timeout", "request-handler-sync/go-ast-positive.go"),
    ("go-request-handler-outbound-call-no-timeout", "request-handler-sync/go-ast-control.go"),
    ("python-unbounded-recursion", "unbounded-recursion/python-depth-limited.py"),
    ("oauth-state-not-random", "oauth-state/oauth-state-positive.py"),
    ("oauth-state-not-random", "oauth-state/oauth-state-keyword-positive.py"),
    ("oauth-state-not-random", "oauth-state/oauth-state-query-positive.py"),
    ("oauth-state-not-random", "oauth-state/oauth-state-random-control.py"),
    ("oauth-state-not-random", "oauth-state/oauth-state-project-state-control.py"),
    ("java-runtime-exec-command-injection", "java-runtime-exec-command-injection.java"),
    ("javascript-unbounded-recursion", "unbounded-recursion/javascript-positive.js"),
    ("javascript-unbounded-recursion", "unbounded-recursion/javascript-depth-limited.js"),
    ("javascript-unbounded-recursion", "unbounded-recursion/typescript-positive.ts"),
    ("javascript-unbounded-recursion", "unbounded-recursion/typescript-depth-limited.ts"),
    ("go-unbounded-recursion", "unbounded-recursion/go-positive.go"),
    ("go-unbounded-recursion", "unbounded-recursion/go-depth-limited.go"),
    ("rust-unbounded-recursion", "unbounded-recursion/rust-positive.rs"),
    ("rust-unbounded-recursion", "unbounded-recursion/rust-depth-limited.rs"),
    ("java-unbounded-recursion", "unbounded-recursion/java-positive.java"),
    ("java-unbounded-recursion", "unbounded-recursion/java-depth-limited.java"),
    ("java-unbounded-recursion", "unbounded-recursion/java-overload-wrapper-control.java"),
    ("java-unbounded-recursion", "unbounded-recursion/java-control-flow-gaps.java"),
    ("kotlin-unbounded-recursion", "unbounded-recursion/kotlin-positive.kt"),
    ("kotlin-unbounded-recursion", "unbounded-recursion/kotlin-depth-limited.kt"),
    ("ruby-unbounded-recursion", "unbounded-recursion/ruby-positive.rb"),
    ("ruby-unbounded-recursion", "unbounded-recursion/ruby-depth-limited.rb"),
    ("php-unbounded-recursion", "unbounded-recursion/php-positive.php"),
    ("php-unbounded-recursion", "unbounded-recursion/php-depth-limited.php"),
    ("c-unbounded-recursion", "unbounded-recursion/c-positive.c"),
    ("c-unbounded-recursion", "unbounded-recursion/c-depth-limited.c"),
    ("cpp-unbounded-recursion", "unbounded-recursion/cpp-positive.cpp"),
    ("cpp-unbounded-recursion", "unbounded-recursion/cpp-depth-limited.cpp"),
    ("csharp-unbounded-recursion", "unbounded-recursion/csharp-positive.cs"),
    ("csharp-unbounded-recursion", "unbounded-recursion/csharp-depth-limited.cs"),
    ("swift-unbounded-recursion", "unbounded-recursion/swift-positive.swift"),
    ("swift-unbounded-recursion", "unbounded-recursion/swift-depth-limited.swift"),
    ("swift-unbounded-recursion", "unbounded-recursion/swift-overload-wrapper-control.swift"),
    ("github-self-hosted-runner-on-pr", "workflows/github-self-hosted-runner-on-pr.yml"),
    ("github-self-hosted-runner-on-pr", "workflows/github-self-hosted-runner-scheduled.yml"),
    ("github-self-hosted-runner-on-pr", "workflows/github-hosted-runner-on-pr.yml"),
    ("github-event-script-injection", "workflows/github-event-script-injection-safe.yml"),
    ("github-actions-secret-in-command", "workflows/github-actions-secret-in-command-single.yml"),
    ("github-actions-secret-in-command", "workflows/github-actions-secret-in-command-block.yml"),
    ("github-actions-secret-in-command", "workflows/github-actions-secret-in-command-safe.yml"),
    ("github-cache-shared-across-trust-boundaries", "workflows/github-cache-key-includes-pr-identity.yml"),
    ("github-artifact-download-and-execute", "workflows/github-artifact-download-read-only.yml"),
    ("github-artifact-download-and-execute", "workflows/github-artifact-execute-without-download.yml"),
    ("github-pull-request-target-head-checkout", "workflows/github-pull-request-target-safe.yml"),
    ("github-workflow-write-all-permissions", "workflows/github-workflow-explicit-read-permissions.yml"),
    ("github-workflow-missing-permissions", "workflows/github-workflow-explicit-read-permissions.yml"),
    ("mcp-risky-server-command", "mcp-config/safe/mcp.json"),
    ("agent-config-hooks", "agent-config/safe/.claude/settings.json"),
    ("tooling-dotfile-override", "tooling-config/safe/.npmrc"),
    ("tooling-dotfile-override", "tooling-config/safe/.yarnrc"),
    ("tooling-dotfile-override", "tooling-config/safe/.yarnrc.yml"),
    ("git-config-code-execution", "repo-config/safe/.gitattributes"),
    ("git-config-code-execution", "repo-config/safe/.gitconfig"),
    ("npm-install-time-script", "install-time-scripts/package-safe.json"),
    ("python-setup-install-command", "install-time-scripts/setup-safe.py"),
    ("cargo-build-script-command", "install-time-scripts/build-safe.rs"),
    ("devcontainer-lifecycle-command", "devcontainer/unsafe/.devcontainer/devcontainer.json"),
    ("devcontainer-lifecycle-command", "devcontainer/safe/.devcontainer/devcontainer.json"),
    ("envrc-remote-code-execution", "envrc/unsafe/.envrc"),
    ("envrc-remote-code-execution", "envrc/safe/.envrc"),
    ("dockerfile-secret-layer", "containers/safe-build/Dockerfile"),
    ("dockerfile-no-user", "containers/with-user/Dockerfile"),
    ("dockerfile-remote-code", "containers/safe-build/Dockerfile"),
    ("container-host-access-enabled", "containers/k8s/no-host-access.yml"),
    ("kubernetes-privilege-escalation-enabled", "containers/k8s/no-privilege-escalation.yml"),
    ("kubernetes-privilege-escalation-enabled", "containers/k8s/overlays/prod/deployment.yaml"),
    ("kubernetes-privilege-escalation-enabled", "containers/charts/demo/templates/deployment.yaml"),
    ("kubernetes-container-missing-resource-limits", "containers/k8s/with-limits.yml"),
    ("kubernetes-container-missing-health-probe", "containers/k8s/with-probe.yml"),
    ("graphql-complexity-limit-not-obvious", "graphql-limits/python-configured.py"),
    ("graphql-complexity-limit-not-obvious", "graphql-limits/javascript-configured.js"),
    ("graphql-complexity-limit-not-obvious", "graphql-limits/go-configured.go"),
    ("graphql-complexity-limit-not-obvious", "graphql-limits/java-configured.java"),
    ("npm-url-git-dependency", "url-git-dependency/package.json"),
    ("npm-url-git-dependency", "url-git-dependency/package-safe-metadata.json"),
    ("go-local-replacement-dependency", "url-git-dependency/go.mod"),
    ("gradle-url-dependency", "url-git-dependency/build.gradle"),
    ("cmake-url-git-dependency", "url-git-dependency/CMakeLists.txt"),
    ("python-url-git-dependency", "url-git-dependency/requirements.txt"),
    ("python-url-git-dependency", "url-git-dependency/pyproject.toml"),
    ("python-url-git-dependency", "url-git-dependency/poetry-project/pyproject.toml"),
    ("python-url-git-dependency", "url-git-dependency/uv-project/pyproject.toml"),
    ("python-url-git-dependency", "url-git-dependency/safe-metadata/pyproject.toml"),
    ("cargo-url-git-dependency", "url-git-dependency/Cargo.toml"),
    ("rubygems-url-git-dependency", "url-git-dependency/Gemfile"),
    ("composer-url-git-dependency", "url-git-dependency/composer.json"),
    ("swift-url-git-dependency", "url-git-dependency/Package.swift"),
    ("npm-install-time-script", "install-time-scripts/package.json"),
    ("python-setup-install-command", "install-time-scripts/setup.py"),
    ("cargo-build-script-command", "install-time-scripts/build.rs"),
    ("npm-floating-dependency-version", "floating-dependency-versions/package.json"),
    ("vcpkg-floating-dependency-version", "floating-dependency-versions/vcpkg.json"),
    ("conan-floating-dependency-version", "floating-dependency-versions/conanfile.txt"),
    ("conan-floating-dependency-version", "floating-dependency-versions/conanfile.py"),
    ("python-floating-dependency-version", "floating-dependency-versions/requirements.txt"),
    ("python-floating-dependency-version", "floating-dependency-versions/pyproject.toml"),
    ("cargo-floating-dependency-version", "floating-dependency-versions/Cargo.toml"),
    ("maven-floating-dependency-version", "floating-dependency-versions/pom.xml"),
    ("rubygems-floating-dependency-version", "floating-dependency-versions/Gemfile"),
    ("composer-floating-dependency-version", "floating-dependency-versions/composer.json"),
    ("gradle-floating-dependency-version", "floating-dependency-versions/build.gradle"),
    ("nuget-floating-dependency-version", "floating-dependency-versions/Example.csproj"),
    ("swift-package-floating-version", "floating-dependency-versions/Package.swift"),
    ("retry-loop-missing-backoff", "unbounded-retry/python.py"),
    ("retry-loop-missing-backoff", "unbounded-retry/javascript.js"),
    ("retry-loop-missing-backoff", "unbounded-retry/typescript.ts"),
    ("retry-loop-missing-backoff", "unbounded-retry/go.go"),
    ("retry-loop-missing-backoff", "unbounded-retry/rust.rs"),
    ("retry-loop-missing-backoff", "unbounded-retry/java.java"),
    ("retry-loop-missing-backoff", "unbounded-retry/kotlin.kt"),
    ("retry-loop-missing-backoff", "unbounded-retry/ruby.rb"),
    ("retry-loop-missing-backoff", "unbounded-retry/php.php"),
    ("retry-loop-missing-backoff", "unbounded-retry/c.c"),
    ("retry-loop-missing-backoff", "unbounded-retry/cpp.cpp"),
    ("retry-loop-missing-backoff", "unbounded-retry/csharp.cs"),
    ("retry-loop-missing-backoff", "unbounded-retry/swift.swift"),
    ("unbounded-retry-loop", "unbounded-retry/python.py"),
    ("unbounded-retry-loop", "unbounded-retry/javascript.js"),
    ("unbounded-retry-loop", "unbounded-retry/typescript.ts"),
    ("unbounded-retry-loop", "unbounded-retry/go.go"),
    ("unbounded-retry-loop", "unbounded-retry/rust.rs"),
    ("unbounded-retry-loop", "unbounded-retry/java.java"),
    ("unbounded-retry-loop", "unbounded-retry/kotlin.kt"),
    ("unbounded-retry-loop", "unbounded-retry/ruby.rb"),
    ("unbounded-retry-loop", "unbounded-retry/php.php"),
    ("unbounded-retry-loop", "unbounded-retry/c.c"),
    ("unbounded-retry-loop", "unbounded-retry/cpp.cpp"),
    ("unbounded-retry-loop", "unbounded-retry/csharp.cs"),
    ("unbounded-retry-loop", "unbounded-retry/swift.swift"),
    ("unbounded-pagination-fetch-all", "unbounded-pagination/python.py"),
    ("unbounded-pagination-fetch-all", "unbounded-pagination/javascript.js"),
    ("unbounded-pagination-fetch-all", "unbounded-pagination/typescript.ts"),
    ("unbounded-pagination-fetch-all", "unbounded-pagination/go.go"),
    ("unbounded-pagination-fetch-all", "unbounded-pagination/rust.rs"),
    ("unbounded-pagination-fetch-all", "unbounded-pagination/java.java"),
    ("unbounded-pagination-fetch-all", "unbounded-pagination/kotlin.kt"),
    ("unbounded-pagination-fetch-all", "unbounded-pagination/ruby.rb"),
    ("unbounded-pagination-fetch-all", "unbounded-pagination/php.php"),
    ("unbounded-pagination-fetch-all", "unbounded-pagination/c.c"),
    ("unbounded-pagination-fetch-all", "unbounded-pagination/cpp.cpp"),
    ("unbounded-pagination-fetch-all", "unbounded-pagination/csharp.cs"),
    ("unbounded-pagination-fetch-all", "unbounded-pagination/swift.swift"),
    ("off-by-one-index-upper-bound", "off-by-one-index-upper-bound/python.py"),
    ("off-by-one-index-upper-bound", "off-by-one-index-upper-bound/javascript.js"),
    ("off-by-one-index-upper-bound", "off-by-one-index-upper-bound/typescript.ts"),
    ("off-by-one-index-upper-bound", "off-by-one-index-upper-bound/go.go"),
    ("off-by-one-index-upper-bound", "off-by-one-index-upper-bound/rust.rs"),
    ("off-by-one-index-upper-bound", "off-by-one-index-upper-bound/java.java"),
    ("off-by-one-index-upper-bound", "off-by-one-index-upper-bound/kotlin.kt"),
    ("off-by-one-index-upper-bound", "off-by-one-index-upper-bound/ruby.rb"),
    ("off-by-one-index-upper-bound", "off-by-one-index-upper-bound/php.php"),
    ("off-by-one-index-upper-bound", "off-by-one-index-upper-bound/c.c"),
    ("off-by-one-index-upper-bound", "off-by-one-index-upper-bound/cpp.cpp"),
    ("off-by-one-index-upper-bound", "off-by-one-index-upper-bound/csharp.cs"),
    ("off-by-one-index-upper-bound", "off-by-one-index-upper-bound/swift.swift"),
    ("python-unbounded-collection-growth", "unbounded-collection-growth/python.py"),
    ("javascript-unbounded-collection-growth", "unbounded-collection-growth/javascript.js"),
    ("javascript-unbounded-collection-growth", "unbounded-collection-growth/typescript.ts"),
    ("go-unbounded-collection-growth", "unbounded-collection-growth/go.go"),
    ("rust-unbounded-collection-growth", "unbounded-collection-growth/rust.rs"),
    ("java-unbounded-collection-growth", "unbounded-collection-growth/java.java"),
    ("kotlin-unbounded-collection-growth", "unbounded-collection-growth/kotlin.kt"),
    ("ruby-unbounded-collection-growth", "unbounded-collection-growth/ruby.rb"),
    ("php-unbounded-collection-growth", "unbounded-collection-growth/php.php"),
    ("c-unbounded-collection-growth", "unbounded-collection-growth/c.c"),
    ("cpp-unbounded-collection-growth", "unbounded-collection-growth/cpp.cpp"),
    ("csharp-unbounded-collection-growth", "unbounded-collection-growth/csharp.cs"),
    ("swift-unbounded-collection-growth", "unbounded-collection-growth/swift.swift"),
    ("python-sort-inside-loop", "sort-inside-loop/python.py"),
    ("javascript-sort-inside-loop", "sort-inside-loop/javascript.js"),
    ("javascript-sort-inside-loop", "sort-inside-loop/typescript.ts"),
    ("go-sort-inside-loop", "sort-inside-loop/go.go"),
    ("rust-sort-inside-loop", "sort-inside-loop/rust.rs"),
    ("java-sort-inside-loop", "sort-inside-loop/java.java"),
    ("kotlin-sort-inside-loop", "sort-inside-loop/kotlin.kt"),
    ("ruby-sort-inside-loop", "sort-inside-loop/ruby.rb"),
    ("php-sort-inside-loop", "sort-inside-loop/php.php"),
    ("c-sort-inside-loop", "sort-inside-loop/c.c"),
    ("cpp-sort-inside-loop", "sort-inside-loop/cpp.cpp"),
    ("csharp-sort-inside-loop", "sort-inside-loop/csharp.cs"),
    ("swift-sort-inside-loop", "sort-inside-loop/swift.swift"),
    ("security-path-todo", "security-path-todo/python.py"),
    ("security-path-todo", "security-path-todo/javascript.js"),
    ("security-path-todo", "security-path-todo/typescript.ts"),
    ("security-path-todo", "security-path-todo/go.go"),
    ("security-path-todo", "security-path-todo/rust.rs"),
    ("security-path-todo", "security-path-todo/java.java"),
    ("security-path-todo", "security-path-todo/kotlin.kt"),
    ("security-path-todo", "security-path-todo/ruby.rb"),
    ("security-path-todo", "security-path-todo/php.php"),
    ("security-path-todo", "security-path-todo/c.c"),
    ("security-path-todo", "security-path-todo/cpp.cpp"),
    ("security-path-todo", "security-path-todo/csharp.cs"),
    ("security-path-todo", "security-path-todo/swift.swift"),
    ("floating-point-equality-literal", "floating-point-equality/python.py"),
    ("floating-point-equality-literal", "floating-point-equality/javascript.js"),
    ("floating-point-equality-literal", "floating-point-equality/typescript.ts"),
    ("floating-point-equality-literal", "floating-point-equality/php.php"),
    ("floating-point-strict-equality-literal", "floating-point-equality/javascript.js"),
    ("floating-point-strict-equality-literal", "floating-point-equality/typescript.ts"),
    ("floating-point-equality-literal", "floating-point-equality/go.go"),
    ("floating-point-equality-literal", "floating-point-equality/rust.rs"),
    ("floating-point-equality-literal", "floating-point-equality/java.java"),
    ("floating-point-equality-literal", "floating-point-equality/kotlin.kt"),
    ("floating-point-equality-literal", "floating-point-equality/ruby.rb"),
    ("floating-point-strict-equality-literal", "floating-point-equality/php.php"),
    ("floating-point-equality-literal", "floating-point-equality/c.c"),
    ("floating-point-equality-literal", "floating-point-equality/cpp.cpp"),
    ("floating-point-equality-literal", "floating-point-equality/csharp.cs"),
    ("floating-point-equality-literal", "floating-point-equality/swift.swift"),
    ("python-case-sensitive-path-compare", "case-sensitive-path-compare/python.py"),
    ("javascript-case-sensitive-path-compare", "case-sensitive-path-compare/javascript.js"),
    ("javascript-case-sensitive-path-compare", "case-sensitive-path-compare/typescript.ts"),
    ("python-mutate-collection-while-iterating", "python-mutate-collection-while-iterating.py"),
    ("shell-command-construction", "shell-command-construction/python.py"),
    ("shell-command-construction", "shell-command-construction/javascript.js"),
    ("weak-crypto-prng", "weak-crypto-prng/python.py"),
    ("weak-crypto-prng", "weak-crypto-prng/javascript.js"),
    ("weak-crypto-prng", "weak-crypto-prng/typescript.ts"),
    ("weak-crypto-prng", "weak-crypto-prng/go.go"),
    ("weak-crypto-prng", "weak-crypto-prng/rust.rs"),
    ("weak-crypto-prng", "weak-crypto-prng/java.java"),
    ("weak-crypto-prng", "weak-crypto-prng/kotlin.kt"),
    ("weak-crypto-prng", "weak-crypto-prng/ruby.rb"),
    ("weak-crypto-prng", "weak-crypto-prng/php.php"),
    ("weak-crypto-prng", "weak-crypto-prng/c.c"),
    ("weak-crypto-prng", "weak-crypto-prng/cpp.cpp"),
    ("weak-crypto-prng", "weak-crypto-prng/csharp.cs"),
    ("weak-crypto-prng", "weak-crypto-prng/swift.swift"),
    ("weak-crypto-obsolete-algorithms", "weak-crypto-obsolete-algorithms/java.java"),
    ("weak-crypto-obsolete-algorithms", "weak-crypto-obsolete-algorithms/kotlin.kt"),
    ("weak-crypto-obsolete-algorithms", "weak-crypto-obsolete-algorithms/python.py"),
    ("weak-crypto-obsolete-algorithms", "weak-crypto-obsolete-algorithms/javascript.js"),
    ("weak-crypto-obsolete-algorithms", "weak-crypto-obsolete-algorithms/typescript.ts"),
    ("weak-crypto-obsolete-algorithms", "weak-crypto-obsolete-algorithms/go.go"),
    ("weak-crypto-obsolete-algorithms", "weak-crypto-obsolete-algorithms/rust.rs"),
    ("weak-crypto-obsolete-algorithms", "weak-crypto-obsolete-algorithms/ruby.rb"),
    ("weak-crypto-obsolete-algorithms", "weak-crypto-obsolete-algorithms/php.php"),
    ("weak-crypto-obsolete-algorithms", "weak-crypto-obsolete-algorithms/c.c"),
    ("weak-crypto-obsolete-algorithms", "weak-crypto-obsolete-algorithms/cpp.cpp"),
    ("weak-crypto-obsolete-algorithms", "weak-crypto-obsolete-algorithms/csharp.cs"),
    ("weak-crypto-obsolete-algorithms", "weak-crypto-obsolete-algorithms/swift.swift"),
    ("java-predictable-security-token", "java-predictable-security-token/java.java"),
    ("java-predictable-random-bytes-token", "java-predictable-security-token/java.java"),
    ("python-global-home-write", "python-global-home-write.py"),
    ("python-unix-only-api", "python-unix-only-api.py"),
    ("weak-crypto-static-salt", "weak-crypto-static-salt/python.py"),
    ("weak-crypto-static-salt", "weak-crypto-static-salt/javascript.js"),
    ("weak-crypto-static-salt", "weak-crypto-static-salt/typescript.ts"),
    ("weak-crypto-static-salt", "weak-crypto-static-salt/go.go"),
    ("weak-crypto-static-salt", "weak-crypto-static-salt/rust.rs"),
    ("weak-crypto-static-salt", "weak-crypto-static-salt/java.java"),
    ("weak-crypto-static-salt", "weak-crypto-static-salt/kotlin.kt"),
    ("weak-crypto-static-salt", "weak-crypto-static-salt/ruby.rb"),
    ("weak-crypto-static-salt", "weak-crypto-static-salt/php.php"),
    ("weak-crypto-static-salt", "weak-crypto-static-salt/c.c"),
    ("weak-crypto-static-salt", "weak-crypto-static-salt/cpp.cpp"),
    ("weak-crypto-static-salt", "weak-crypto-static-salt/csharp.cs"),
    ("weak-crypto-static-salt", "weak-crypto-static-salt/swift.swift"),
    ("weak-crypto-short-key", "weak-crypto-short-key/python.py"),
    ("weak-crypto-short-key", "weak-crypto-short-key/javascript.js"),
    ("weak-crypto-short-key", "weak-crypto-short-key/typescript.ts"),
    ("weak-crypto-short-key", "weak-crypto-short-key/go.go"),
    ("weak-crypto-short-key", "weak-crypto-short-key/rust.rs"),
    ("weak-crypto-short-key", "weak-crypto-short-key/java.java"),
    ("weak-crypto-short-key", "weak-crypto-short-key/kotlin.kt"),
    ("weak-crypto-short-key", "weak-crypto-short-key/ruby.rb"),
    ("weak-crypto-short-key", "weak-crypto-short-key/php.php"),
    ("weak-crypto-short-key", "weak-crypto-short-key/c.c"),
    ("weak-crypto-short-key", "weak-crypto-short-key/cpp.cpp"),
    ("weak-crypto-short-key", "weak-crypto-short-key/csharp.cs"),
    ("weak-crypto-short-key", "weak-crypto-short-key/swift.swift"),
    ("weak-crypto-short-key", "weak-crypto-short-key/python-comparison-control.py"),
    ("weak-crypto-static-iv", "weak-crypto-static-iv/python.py"),
    ("weak-crypto-static-iv", "weak-crypto-static-iv/javascript.js"),
    ("weak-crypto-static-iv", "weak-crypto-static-iv/typescript.ts"),
    ("weak-crypto-static-iv", "weak-crypto-static-iv/go.go"),
    ("weak-crypto-static-iv", "weak-crypto-static-iv/rust.rs"),
    ("weak-crypto-static-iv", "weak-crypto-static-iv/java.java"),
    ("weak-crypto-static-iv", "weak-crypto-static-iv/kotlin.kt"),
    ("weak-crypto-static-iv", "weak-crypto-static-iv/ruby.rb"),
    ("weak-crypto-static-iv", "weak-crypto-static-iv/php.php"),
    ("weak-crypto-static-iv", "weak-crypto-static-iv/c.c"),
    ("weak-crypto-static-iv", "weak-crypto-static-iv/cpp.cpp"),
    ("weak-crypto-static-iv", "weak-crypto-static-iv/csharp.cs"),
    ("weak-crypto-static-iv", "weak-crypto-static-iv/swift.swift"),
    ("weak-crypto-ecb", "weak-crypto-ecb/python.py"),
    ("weak-crypto-ecb", "weak-crypto-ecb/javascript.js"),
    ("weak-crypto-ecb", "weak-crypto-ecb/typescript.ts"),
    ("weak-crypto-ecb", "weak-crypto-ecb/go.go"),
    ("weak-crypto-ecb", "weak-crypto-ecb/rust.rs"),
    ("weak-crypto-ecb", "weak-crypto-ecb/java.java"),
    ("weak-crypto-ecb", "weak-crypto-ecb/kotlin.kt"),
    ("weak-crypto-ecb", "weak-crypto-ecb/ruby.rb"),
    ("weak-crypto-ecb", "weak-crypto-ecb/php.php"),
    ("weak-crypto-ecb", "weak-crypto-ecb/c.c"),
    ("weak-crypto-ecb", "weak-crypto-ecb/cpp.cpp"),
    ("weak-crypto-ecb", "weak-crypto-ecb/csharp.cs"),
    ("weak-crypto-ecb", "weak-crypto-ecb/swift.swift"),
    ("weak-crypto-ecb", "weak-crypto-safe-controls.py"),
    ("weak-crypto-prng", "weak-crypto-safe-controls.py"),
    ("weak-crypto-static-iv", "weak-crypto-safe-controls.py"),
    ("weak-crypto-static-salt", "weak-crypto-safe-controls.py"),
    ("weak-crypto-md5-sha1", "weak-crypto-safe-controls.py"),
    ("weak-crypto-short-key", "weak-crypto-safe-controls.py"),
    ("weak-crypto-ecb", "weak-crypto-safe/javascript.js"),
    ("weak-crypto-prng", "weak-crypto-safe/javascript.js"),
    ("weak-crypto-static-iv", "weak-crypto-safe/javascript.js"),
    ("weak-crypto-static-salt", "weak-crypto-safe/javascript.js"),
    ("weak-crypto-md5-sha1", "weak-crypto-safe/javascript.js"),
    ("weak-crypto-short-key", "weak-crypto-safe/javascript.js"),
    ("weak-crypto-ecb", "weak-crypto-safe/typescript.ts"),
    ("weak-crypto-prng", "weak-crypto-safe/typescript.ts"),
    ("weak-crypto-static-iv", "weak-crypto-safe/typescript.ts"),
    ("weak-crypto-static-salt", "weak-crypto-safe/typescript.ts"),
    ("weak-crypto-md5-sha1", "weak-crypto-safe/typescript.ts"),
    ("weak-crypto-short-key", "weak-crypto-safe/typescript.ts"),
    ("weak-crypto-ecb", "weak-crypto-safe/go.go"),
    ("weak-crypto-prng", "weak-crypto-safe/go.go"),
    ("weak-crypto-static-iv", "weak-crypto-safe/go.go"),
    ("weak-crypto-static-salt", "weak-crypto-safe/go.go"),
    ("weak-crypto-md5-sha1", "weak-crypto-safe/go.go"),
    ("weak-crypto-short-key", "weak-crypto-safe/go.go"),
    ("weak-crypto-ecb", "weak-crypto-safe/rust.rs"),
    ("weak-crypto-prng", "weak-crypto-safe/rust.rs"),
    ("weak-crypto-static-iv", "weak-crypto-safe/rust.rs"),
    ("weak-crypto-static-salt", "weak-crypto-safe/rust.rs"),
    ("weak-crypto-md5-sha1", "weak-crypto-safe/rust.rs"),
    ("weak-crypto-short-key", "weak-crypto-safe/rust.rs"),
    ("weak-crypto-ecb", "weak-crypto-safe/java.java"),
    ("weak-crypto-prng", "weak-crypto-safe/java.java"),
    ("weak-crypto-static-iv", "weak-crypto-safe/java.java"),
    ("weak-crypto-static-salt", "weak-crypto-safe/java.java"),
    ("weak-crypto-md5-sha1", "weak-crypto-safe/java.java"),
    ("weak-crypto-short-key", "weak-crypto-safe/java.java"),
    ("weak-crypto-ecb", "weak-crypto-safe/kotlin.kt"),
    ("weak-crypto-prng", "weak-crypto-safe/kotlin.kt"),
    ("weak-crypto-static-iv", "weak-crypto-safe/kotlin.kt"),
    ("weak-crypto-static-salt", "weak-crypto-safe/kotlin.kt"),
    ("weak-crypto-md5-sha1", "weak-crypto-safe/kotlin.kt"),
    ("weak-crypto-short-key", "weak-crypto-safe/kotlin.kt"),
    ("weak-crypto-ecb", "weak-crypto-safe/ruby.rb"),
    ("weak-crypto-prng", "weak-crypto-safe/ruby.rb"),
    ("weak-crypto-static-iv", "weak-crypto-safe/ruby.rb"),
    ("weak-crypto-static-salt", "weak-crypto-safe/ruby.rb"),
    ("weak-crypto-md5-sha1", "weak-crypto-safe/ruby.rb"),
    ("weak-crypto-short-key", "weak-crypto-safe/ruby.rb"),
    ("weak-crypto-ecb", "weak-crypto-safe/php.php"),
    ("weak-crypto-prng", "weak-crypto-safe/php.php"),
    ("weak-crypto-static-iv", "weak-crypto-safe/php.php"),
    ("weak-crypto-static-salt", "weak-crypto-safe/php.php"),
    ("weak-crypto-md5-sha1", "weak-crypto-safe/php.php"),
    ("weak-crypto-short-key", "weak-crypto-safe/php.php"),
    ("weak-crypto-ecb", "weak-crypto-safe/c.c"),
    ("weak-crypto-prng", "weak-crypto-safe/c.c"),
    ("weak-crypto-static-iv", "weak-crypto-safe/c.c"),
    ("weak-crypto-static-salt", "weak-crypto-safe/c.c"),
    ("weak-crypto-md5-sha1", "weak-crypto-safe/c.c"),
    ("weak-crypto-short-key", "weak-crypto-safe/c.c"),
    ("weak-crypto-ecb", "weak-crypto-safe/cpp.cpp"),
    ("weak-crypto-prng", "weak-crypto-safe/cpp.cpp"),
    ("weak-crypto-static-iv", "weak-crypto-safe/cpp.cpp"),
    ("weak-crypto-static-salt", "weak-crypto-safe/cpp.cpp"),
    ("weak-crypto-md5-sha1", "weak-crypto-safe/cpp.cpp"),
    ("weak-crypto-short-key", "weak-crypto-safe/cpp.cpp"),
    ("weak-crypto-ecb", "weak-crypto-safe/csharp.cs"),
    ("weak-crypto-prng", "weak-crypto-safe/csharp.cs"),
    ("weak-crypto-static-iv", "weak-crypto-safe/csharp.cs"),
    ("weak-crypto-static-salt", "weak-crypto-safe/csharp.cs"),
    ("weak-crypto-md5-sha1", "weak-crypto-safe/csharp.cs"),
    ("weak-crypto-short-key", "weak-crypto-safe/csharp.cs"),
    ("weak-crypto-ecb", "weak-crypto-safe/swift.swift"),
    ("weak-crypto-prng", "weak-crypto-safe/swift.swift"),
    ("weak-crypto-static-iv", "weak-crypto-safe/swift.swift"),
    ("weak-crypto-static-salt", "weak-crypto-safe/swift.swift"),
    ("weak-crypto-md5-sha1", "weak-crypto-safe/swift.swift"),
    ("weak-crypto-short-key", "weak-crypto-safe/swift.swift"),
    ("python-set-intersection-hint", "python-set-intersection-hint.py"),
    ("crlf-sensitive-multiline-regex", "crlf-sensitive/python.py"),
    ("crlf-sensitive-multiline-regex", "crlf-sensitive/javascript.js"),
    ("crlf-sensitive-multiline-regex", "crlf-sensitive/go.go"),
    ("python-misplaced-suppression", "python-misplaced-suppression.py"),
    ("developer-absolute-path", "absolute-path/python.py"),
    ("developer-absolute-path", "absolute-path/javascript.js"),
    ("developer-absolute-path", "absolute-path/typescript.ts"),
    ("developer-absolute-path", "absolute-path/go.go"),
    ("developer-absolute-path", "absolute-path/rust.rs"),
    ("developer-absolute-path", "absolute-path/java.java"),
    ("developer-absolute-path", "absolute-path/kotlin.kt"),
    ("developer-absolute-path", "absolute-path/ruby.rb"),
    ("developer-absolute-path", "absolute-path/php.php"),
    ("developer-absolute-path", "absolute-path/c.c"),
    ("developer-absolute-path", "absolute-path/cpp.cpp"),
    ("developer-absolute-path", "absolute-path/csharp.cs"),
    ("developer-absolute-path", "absolute-path/swift.swift"),
    ("world-writable-permissions", "world-writable/python.py"),
    ("world-writable-permissions", "world-writable/javascript.js"),
    ("world-writable-permissions", "world-writable/typescript.ts"),
    ("world-writable-permissions", "world-writable/go.go"),
    ("world-writable-permissions", "world-writable/rust.rs"),
    ("world-writable-permissions", "world-writable/java.java"),
    ("world-writable-permissions", "world-writable/kotlin.kt"),
    ("world-writable-permissions", "world-writable/ruby.rb"),
    ("world-writable-permissions", "world-writable/php.php"),
    ("world-writable-permissions", "world-writable/c.c"),
    ("world-writable-permissions", "world-writable/cpp.cpp"),
    ("world-writable-permissions", "world-writable/csharp.cs"),
    ("world-writable-permissions", "world-writable/swift.swift"),
    ("rust-panic-unwrap", "rust-panic-unwrap.rs"),
    ("go-panic", "go-panic.go"),
    ("python-predictable-temp-file", "python-predictable-temp-file.py"),
    ("c-predictable-temp-file", "c-predictable-temp-file.c"),
    ("c-predictable-temp-file", "cpp-predictable-temp-file.cpp"),
    ("shell-predictable-temp-file", "shell-predictable-temp-file.sh"),
    ("vscode-folder-open-task", "editor-auto/.vscode/tasks.json"),
    ("vscode-folder-open-task", "editor-manual/.vscode/tasks.json"),
    ("git-config-code-execution", "repo-config/unsafe/.gitconfig"),
    ("git-config-code-execution", "repo-config/unsafe/.gitattributes"),
    ("git-config-code-execution", "repo-config/safe/.gitconfig"),
    ("git-config-code-execution", "repo-config/safe/.gitattributes"),
    ("agent-config-hooks", "agent-config/unsafe/.claude/settings.json"),
    ("agent-config-hooks", "agent-config/safe/.claude/settings.json"),
    ("agent-config-hooks", "agent-config/unsafe/.cursor/hooks.json"),
    ("mcp-risky-server-command", "mcp-config/unsafe/.mcp.json"),
    ("mcp-risky-server-command", "mcp-config/safe/mcp.json"),
    ("trojan-source-control-character", "trojan-source/python.py"),
    ("trojan-source-control-character", "trojan-source/javascript.js"),
    ("trojan-source-control-character", "trojan-source/typescript.ts"),
    ("trojan-source-control-character", "trojan-source/go.go"),
    ("trojan-source-control-character", "trojan-source/rust.rs"),
    ("trojan-source-control-character", "trojan-source/java.java"),
    ("trojan-source-control-character", "trojan-source/kotlin.kt"),
    ("trojan-source-control-character", "trojan-source/ruby.rb"),
    ("trojan-source-control-character", "trojan-source/php.php"),
    ("trojan-source-control-character", "trojan-source/c.c"),
    ("trojan-source-control-character", "trojan-source/cpp.cpp"),
    ("trojan-source-control-character", "trojan-source/csharp.cs"),
    ("trojan-source-control-character", "trojan-source/swift.swift"),
    ("trojan-source-control-character", "trojan-source/safe.py"),
    ("trojan-source-control-character", "trojan-source-safe/c.c"),
    ("trojan-source-control-character", "trojan-source-safe/cpp.cpp"),
    ("trojan-source-control-character", "trojan-source-safe/csharp.cs"),
    ("trojan-source-control-character", "trojan-source-safe/bom.cs"),
    ("trojan-source-control-character", "trojan-source-safe/zwnj.ts"),
    ("trojan-source-control-character", "trojan-source-safe/go.go"),
    ("trojan-source-control-character", "trojan-source-safe/java.java"),
    ("trojan-source-control-character", "trojan-source-safe/javascript.js"),
    ("trojan-source-control-character", "trojan-source-safe/kotlin.kt"),
    ("trojan-source-control-character", "trojan-source-safe/php.php"),
    ("trojan-source-control-character", "trojan-source-safe/python.py"),
    ("trojan-source-control-character", "trojan-source-safe/ruby.rb"),
    ("trojan-source-control-character", "trojan-source-safe/rust.rs"),
    ("trojan-source-control-character", "trojan-source-safe/swift.swift"),
    ("trojan-source-control-character", "trojan-source-safe/typescript.ts"),
    ("tooling-dotfile-override", "tooling-config/unsafe/.npmrc"),
    ("tooling-dotfile-override", "tooling-config/unsafe/.yarnrc"),
    ("tooling-dotfile-override", "tooling-config/unsafe/.yarnrc.yml"),
    ("tooling-dotfile-override", "tooling-config/unsafe/pip.conf"),
    ("tooling-dotfile-override", "tooling-config/unsafe/.cargo/config.toml"),
    ("tooling-dotfile-override", "tooling-config/unsafe/.bazelrc"),
    ("tooling-dotfile-override", "tooling-config/safe/.npmrc"),
    ("tooling-dotfile-override", "tooling-config/safe/.yarnrc"),
    ("tooling-dotfile-override", "tooling-config/safe/.yarnrc.yml"),
    ("agent-instruction-hidden-content", "agent-instructions/unsafe/AGENTS.md"),
    ("agent-instruction-hidden-content", "agent-instructions/safe/AGENTS.md"),
    ("python-none-and-literal-identity", "python-none-and-literal-identity.py"),
    ("python-text-read-no-encoding", "python-text-read-no-encoding.py"),
    ("python-implicit-text-encoding", "python-text-read-no-encoding.py"),
    ("javascript-uncapped-parent-walk", "javascript-uncapped-parent-walk.js"),
    ("javascript-uncapped-parent-walk", "javascript-uncapped-parent-walk.ts"),
    ("go-uncapped-parent-walk", "go-uncapped-parent-walk.go"),
    ("python-file-read-in-loop", "python-file-read-in-loop.py"),
    ("ruby-file-read-in-loop", "ruby-file-read-in-loop.rb"),
    ("javascript-file-read-in-loop", "javascript-file-read-in-loop.js"),
    ("javascript-file-read-in-loop", "javascript-file-read-in-loop.ts"),
    ("go-file-read-in-loop", "go-file-read-in-loop.go"),
    ("rust-file-read-in-loop", "rust-file-read-in-loop.rs"),
    ("weak-crypto-md5-sha1", "weak-crypto/python.py"),
    ("weak-crypto-md5-sha1", "weak-crypto/javascript.js"),
    ("weak-crypto-md5-sha1", "weak-crypto/typescript.ts"),
    ("weak-crypto-md5-sha1", "weak-crypto/go.go"),
    ("weak-crypto-md5-sha1", "weak-crypto/rust.rs"),
    ("weak-crypto-md5-sha1", "weak-crypto/java.java"),
    ("weak-crypto-md5-sha1", "weak-crypto/kotlin.kt"),
    ("weak-crypto-md5-sha1", "weak-crypto/ruby.rb"),
    ("weak-crypto-md5-sha1", "weak-crypto/php.php"),
    ("weak-crypto-md5-sha1", "weak-crypto/c.c"),
    ("weak-crypto-md5-sha1", "weak-crypto/cpp.cpp"),
    ("weak-crypto-md5-sha1", "weak-crypto/csharp.cs"),
    ("weak-crypto-md5-sha1", "weak-crypto/swift.swift"),
    ("weak-crypto-md5-sha1", "weak-crypto/safe.py"),
    ("weak-crypto-md5-sha1", "weak-crypto-comments/go.go"),
    ("weak-crypto-md5-sha1", "weak-crypto-comments/python.py"),
    ("weak-crypto-md5-sha1", "weak-crypto-comments/typescript.ts"),
    ("weak-crypto-md5-sha1", "weak-crypto/php-nested.php"),
    ("regex-catastrophic-backtracking", "regex-redos/python.py"),
    ("regex-catastrophic-backtracking", "regex-redos/javascript.js"),
    ("regex-catastrophic-backtracking", "regex-redos/typescript.ts"),
    ("regex-catastrophic-backtracking", "regex-redos/java.java"),
    ("regex-catastrophic-backtracking", "regex-redos/go.go"),
    ("regex-catastrophic-backtracking", "regex-redos/c.c"),
    ("regex-catastrophic-backtracking", "regex-redos/cpp.cpp"),
    ("regex-catastrophic-backtracking", "regex-redos/csharp.cs"),
    ("regex-catastrophic-backtracking", "regex-redos/kotlin.kt"),
    ("regex-catastrophic-backtracking", "regex-redos/php.php"),
    ("regex-catastrophic-backtracking", "regex-redos/ruby.rb"),
    ("regex-catastrophic-backtracking", "regex-redos/swift.swift"),
    ("python-follow-symlinks", "python-follow-symlinks.py"),
    ("java-follow-symlinks", "java-follow-symlinks.java"),
    ("go-manual-symlink-walk", "go-manual-symlink-walk.go"),
    ("dockerfile-no-user", "containers/no-user/Dockerfile"),
    ("dockerfile-no-user", "containers/with-user/Dockerfile"),
    ("dockerfile-no-user", "containers/multistage-final-root/Dockerfile"),
    ("dockerfile-no-user", "containers/multistage-final-user/Dockerfile"),
    ("dockerfile-unpinned-base-image", "containers/unpinned-base-image/Dockerfile"),
    ("dockerfile-unpinned-base-image", "containers/pinned-base-image/Dockerfile"),
    ("dockerfile-remote-code", "containers/remote-script/Dockerfile"),
    ("dockerfile-remote-code", "containers/safe-build/Dockerfile"),
    ("dockerfile-secret-layer", "containers/secret-layer/Dockerfile"),
    ("dockerfile-secret-layer", "containers/safe-build/Dockerfile"),
    ("github-actions-unpinned", "workflows/github-actions-unpinned.yml"),
    ("github-actions-unpinned", "workflows/github-actions-unpinned-safe.yml"),
    ("github-pull-request-target-head-checkout", "workflows/github-pull-request-target-head-checkout.yml"),
    ("github-pull-request-target-head-checkout", "workflows/github-pull-request-target-safe.yml"),
    ("github-event-script-injection", "workflows/github-event-script-injection.yml"),
    ("github-event-script-injection", "workflows/github-event-script-injection-safe.yml"),
    ("github-workflow-write-all-permissions", "workflows/github-workflow-write-all-permissions.yml"),
    ("github-workflow-write-all-permissions", "workflows/github-workflow-read-permissions.yml"),
    ("github-workflow-missing-permissions", "workflows/github-workflow-missing-permissions.yml"),
    ("github-workflow-missing-permissions", "workflows/github-workflow-explicit-read-permissions.yml"),
    ("python-mutable-default", "python-mutable-default.py"),
    ("python-swallowed-exception", "python-swallowed-exception.py"),
    ("python-return-in-finally", "python-return-in-finally.py"),
    ("python-subprocess-text-no-encoding", "python-subprocess-text-no-encoding.py"),
    ("python-relative-path-not-normalized", "python-relative-path-not-normalized.py"),
    ("python-http-no-timeout", "python-http-no-timeout.py"),
    ("javascript-http-no-timeout", "javascript-http-no-timeout.js"),
    ("javascript-http-no-timeout", "javascript-http-no-timeout.ts"),
    ("go-http-no-timeout", "go-http-no-timeout.go"),
    ("java-http-no-timeout", "java-http-no-timeout.java"),
    ("python-tls-verification-disabled", "python-tls-verification-disabled.py"),
    ("javascript-tls-verification-disabled", "javascript-tls-verification-disabled.js"),
    ("javascript-tls-verification-disabled", "typescript-tls-verification-disabled.ts"),
    ("go-tls-verification-disabled", "go-tls-verification-disabled.go"),
    ("rust-tls-verification-disabled", "rust-tls-verification-disabled.rs"),
    ("rust-tls-hostname-boolean-inversion-hint", "rust-tls-hostname-inversion.rs"),
    ("ruby-tls-verification-disabled", "ruby-tls-verification-disabled.rb"),
    ("php-tls-verification-disabled", "php-tls-verification-disabled.php"),
    ("java-tls-verification-disabled", "java-tls-verification-disabled.java"),
    ("java-trust-all-x509-manager", "java-trust-all-x509-manager.java"),
    ("kotlin-tls-verification-disabled", "kotlin-tls-verification-disabled.kt"),
    ("csharp-tls-verification-disabled", "csharp-tls-verification-disabled.cs"),
    ("c-tls-verification-disabled", "c-tls-verification-disabled.c"),
    ("c-tls-verification-disabled", "cpp-tls-verification-disabled.cpp"),
    ("swift-tls-verification-disabled", "swift-tls-verification-disabled.swift"),
    ("python-unsafe-deserialization", "python-unsafe-deserialization.py"),
    ("ruby-unsafe-deserialization", "ruby-unsafe-deserialization.rb"),
    ("php-unsafe-deserialization", "php-unsafe-deserialization.php"),
    ("java-unsafe-deserialization", "java-unsafe-deserialization.java"),
    ("java-unsafe-deserialization", "java-unsafe-deserialization-safe.java"),
    ("java-jackson-polymorphic-deserialization", "java-jackson-polymorphic-deserialization.java"),
    ("csharp-jsonnet-unsafe-typenamehandling", "csharp-jsonnet-unsafe-typenamehandling.cs"),
    ("csharp-unsafe-deserialization", "csharp-unsafe-deserialization.cs"),
    ("python-parse-missing-recursionerror", "python-parse-missing-recursionerror.py"),
    ("python-unbounded-lru-cache", "python-unbounded-lru-cache.py"),
    ("python-xml-external-entities-enabled", "python-xml-external-entities-enabled.py"),
    ("python-exception-text-in-http-response", "exception-response/python.py"),
    ("javascript-exception-text-in-http-response", "exception-response/javascript.js"),
    ("javascript-exception-text-in-http-response", "exception-response/static/asset.js"),
    ("javascript-exception-text-in-http-response", "exception-response/bundled/asset.umd.js"),
    ("javascript-exception-text-in-http-response", "exception-response/typescript.ts"),
    ("java-exception-text-in-http-response", "exception-response/java.java"),
    ("javascript-xml-external-entities-enabled", "javascript-xml-entity-expansion-enabled.js"),
    ("javascript-xml-external-entities-enabled", "javascript-xml-entity-expansion-enabled.ts"),
    ("java-xml-entity-expansion-enabled", "java-xml-entity-expansion-enabled.java"),
    ("kotlin-xml-entity-expansion-enabled", "kotlin-xml-entity-expansion-enabled.kt"),
    ("csharp-xml-entity-expansion-enabled", "csharp-xml-entity-expansion-enabled.cs"),
    ("php-xml-entity-expansion-enabled", "php-xml-entity-expansion-enabled.php"),
    ("ruby-xml-entity-expansion-enabled", "ruby-xml-entity-expansion-enabled.rb"),
    ("c-xml-external-entities-enabled", "xml-xxe/libxml2.c"),
    ("cpp-xml-external-entities-enabled", "xml-xxe/libxml2.cpp"),
    ("swift-xml-external-entities-enabled", "xml-xxe/swift.swift"),
    ("python-yaml-alias-bomb", "python-yaml-alias-bomb.py"),
    ("ruby-yaml-alias-bomb", "ruby-yaml-alias-bomb.rb"),
    ("javascript-yaml-alias-bomb", "javascript-yaml-alias-bomb.js"),
    ("javascript-yaml-alias-bomb", "javascript-yaml-alias-bomb.ts"),
    ("python-uncapped-parent-walk", "python-uncapped-parent-walk.py"),
    ("python-regex-compile-in-loop", "python-regex-compile-in-loop.py"),
    ("javascript-regex-compile-in-loop", "javascript-regex-compile-in-loop.js"),
    ("javascript-regex-compile-in-loop", "javascript-regex-compile-in-loop.ts"),
    ("python-implicit-text-encoding", "python-implicit-text-encoding.py"),
    ("javascript-implicit-text-encoding", "javascript-implicit-text-encoding.js"),
    ("javascript-implicit-text-encoding", "javascript-implicit-text-encoding.ts"),
    ("java-implicit-text-encoding", "java-implicit-text-encoding.java"),
    ("python-subprocess-no-timeout", "python-subprocess-no-timeout.py"),
    ("javascript-subprocess-no-timeout", "javascript-subprocess-no-timeout.js"),
    ("javascript-subprocess-no-timeout", "javascript-subprocess-no-timeout.ts"),
    ("go-subprocess-no-timeout", "go-subprocess-no-timeout.go"),
    ("javascript-swallowed-exception", "javascript-swallowed-exception.js"),
    ("javascript-swallowed-exception", "typescript-swallowed-exception.ts"),
    ("javascript-return-in-finally", "javascript-return-in-finally.js"),
    ("javascript-return-in-finally", "typescript-return-in-finally.ts"),
    ("java-swallowed-exception", "java-swallowed-exception.java"),
    ("java-return-in-finally", "java-return-in-finally.java"),
    ("csharp-swallowed-exception", "csharp-swallowed-exception.cs"),
    ("python-unbounded-request-body-read", "unbounded-stream-read/python.py"),
    ("unbounded-request-stream-read", "unbounded-stream-read/javascript.js"),
    ("unbounded-request-stream-read", "unbounded-stream-read/typescript.ts"),
    ("unbounded-request-stream-read", "unbounded-stream-read/go.go"),
    ("unbounded-request-stream-read", "unbounded-stream-read/java.java"),
    ("ruby-unbounded-request-stream-read", "unbounded-stream-read/ruby.rb"),
    ("unbounded-request-stream-read", "unbounded-stream-read/php.php"),
    ("unbounded-request-stream-read", "unbounded-stream-read/Tests/request-body.php"),
    ("csharp-unbounded-request-stream-read", "unbounded-stream-read/csharp.cs"),
    ("unbounded-request-stream-read", "unbounded-stream-read/kotlin.kt"),
    ("unbounded-request-stream-read", "unbounded-stream-read/rust.rs"),
    ("unbounded-request-stream-read", "unbounded-stream-read/swift.swift"),
    ("python-unbounded-request-body-read", "unbounded-stream-read/python-request-body.py"),
    ("unbounded-archive-extraction", "decompression-bomb/python.py"),
    ("unbounded-archive-extraction", "decompression-bomb/python-aliases.py"),
    ("unbounded-archive-extraction", "decompression-bomb/javascript.js"),
    ("unbounded-archive-extraction", "decompression-bomb/typescript.ts"),
    ("unbounded-archive-extraction", "decompression-bomb/go.go"),
    ("unbounded-archive-extraction", "decompression-bomb/java.java"),
    ("unbounded-archive-extraction", "decompression-bomb/java-files-copy.java"),
    ("unbounded-archive-extraction", "decompression-bomb/kotlin.kt"),
    ("unbounded-archive-extraction", "decompression-bomb/php.php"),
    ("unbounded-archive-extraction", "decompression-bomb/ruby.rb"),
    ("unbounded-archive-extraction", "decompression-bomb/c.c"),
    ("unbounded-archive-extraction", "decompression-bomb/cpp.cpp"),
    ("unbounded-archive-extraction", "decompression-bomb/csharp.cs"),
    ("unbounded-archive-extraction", "decompression-bomb/rust.rs"),
    ("unbounded-archive-extraction", "decompression-bomb/swift.swift"),
    ("unbounded-archive-extraction", "decompression-bomb/python-bounded-control.py"),
    ("unbounded-archive-extraction", "decompression-bomb/javascript-bounded-control.js"),
    ("unbounded-archive-extraction", "decompression-bomb/typescript-bounded-control.ts"),
    ("unbounded-archive-extraction", "decompression-bomb/go-bounded-control.go"),
    ("unbounded-archive-extraction", "decompression-bomb/java-bounded-control.java"),
    ("unbounded-image-decode", "unbounded-image-decode/python.py"),
    ("unbounded-image-decode", "unbounded-image-decode/javascript.js"),
    ("unbounded-image-decode", "unbounded-image-decode/php.php"),
    ("unbounded-whole-file-read", "unbounded-whole-file-read/javascript.js"),
    ("unbounded-whole-file-read", "unbounded-whole-file-read/typescript.ts"),
    ("python-repository-file-read-without-visible-size-cap", "unbounded-whole-file-read/python-variable-positive.py"),
    ("python-repository-file-read-without-visible-size-cap", "unbounded-whole-file-read/python-variable-control.py"),
    ("python-repository-file-read-without-visible-size-cap", "unbounded-whole-file-read/python-capped-read-control.py"),
    ("python-sort-inside-loop", "sort-inside-loop/python-sorted-iterable-control.py"),
    ("sql-select-star", "sql-select-star/comment-control.py"),
    ("dropped-pure-call-result", "dropped-pure-call-result/python.py"),
    ("dropped-pure-call-result", "dropped-pure-call-result/javascript.js"),
    ("dropped-pure-call-result", "dropped-pure-call-result/typescript.ts"),
    ("dropped-pure-call-result", "dropped-pure-call-result/python-filesystem-replace-control.py"),
    ("python-archive-path-traversal", "archive-path-traversal/python.py"),
    ("javascript-archive-path-traversal", "archive-path-traversal/javascript.js"),
    ("javascript-archive-path-traversal", "archive-path-traversal/typescript.ts"),
    ("go-archive-path-traversal", "archive-path-traversal/go.go"),
    ("java-archive-path-traversal", "archive-path-traversal/java.java"),
    ("java-zip4j-extraction-path-not-contained", "archive-path-traversal/java.java"),
    ("javascript-unbounded-cache", "unbounded-cache/javascript.js"),
    ("javascript-unbounded-cache", "unbounded-cache/typescript.ts"),
    ("cache-like-container-may-grow-unbounded", "unbounded-cache/memory-cache-python.py"),
    ("cache-like-container-may-grow-unbounded", "unbounded-cache/memory-cache-javascript.js"),
    ("cache-like-container-may-grow-unbounded", "unbounded-cache/memory-cache-typescript.ts"),
    ("cache-like-container-may-grow-unbounded", "unbounded-cache/memory-cache-go.go"),
    ("cache-like-container-may-grow-unbounded", "unbounded-cache/memory-cache-rust.rs"),
    ("cache-like-container-may-grow-unbounded", "unbounded-cache/memory-cache-java.java"),
    ("cache-like-container-may-grow-unbounded", "unbounded-cache/memory-cache-kotlin.kt"),
    ("cache-like-container-may-grow-unbounded", "unbounded-cache/memory-cache-ruby.rb"),
    ("cache-like-container-may-grow-unbounded", "unbounded-cache/memory-cache-php.php"),
    ("cache-like-container-may-grow-unbounded", "unbounded-cache/memory-cache-c.c"),
    ("cache-like-container-may-grow-unbounded", "unbounded-cache/memory-cache-cpp.cpp"),
    ("cache-like-container-may-grow-unbounded", "unbounded-cache/memory-cache-csharp.cs"),
    ("cache-like-container-may-grow-unbounded", "unbounded-cache/memory-cache-swift.swift"),
    ("python-row-wise-dataframe", "python-row-wise-dataframe.py"),
    ("python-slice-skips-first-element", "python-slice-skips-first-element.py"),
    ("python-partial-fallback-return", "python-partial-fallback-return.py"),
    ("bind-all-interfaces", "bind-all-interfaces/python.py"),
    ("bind-all-interfaces", "bind-all-interfaces/javascript.js"),
    ("bind-all-interfaces", "bind-all-interfaces/typescript.ts"),
    ("bind-all-interfaces", "bind-all-interfaces/go.go"),
    ("bind-all-interfaces", "bind-all-interfaces/rust.rs"),
    ("bind-all-interfaces", "bind-all-interfaces/java.java"),
    ("bind-all-interfaces", "bind-all-interfaces/kotlin.kt"),
    ("bind-all-interfaces", "bind-all-interfaces/ruby.rb"),
    ("bind-all-interfaces", "bind-all-interfaces/php.php"),
    ("bind-all-interfaces", "bind-all-interfaces/c.c"),
    ("bind-all-interfaces", "bind-all-interfaces/cpp.cpp"),
    ("bind-all-interfaces", "bind-all-interfaces/csharp.cs"),
    ("bind-all-interfaces", "bind-all-interfaces/swift.swift"),
    ("lexical-version-string-comparison", "lexical-version-comparison/python.py"),
    ("lexical-version-string-comparison", "lexical-version-comparison/javascript.js"),
    ("lexical-version-string-comparison", "lexical-version-comparison/typescript.ts"),
    ("lexical-version-string-comparison", "lexical-version-comparison/go.go"),
    ("lexical-version-string-comparison", "lexical-version-comparison/rust.rs"),
    ("lexical-version-string-comparison", "lexical-version-comparison/java.java"),
    ("lexical-version-string-comparison", "lexical-version-comparison/kotlin.kt"),
    ("lexical-version-string-comparison", "lexical-version-comparison/ruby.rb"),
    ("lexical-version-string-comparison", "lexical-version-comparison/php.php"),
    ("lexical-version-string-comparison", "lexical-version-comparison/c.c"),
    ("lexical-version-string-comparison", "lexical-version-comparison/cpp.cpp"),
    ("lexical-version-string-comparison", "lexical-version-comparison/csharp.cs"),
    ("lexical-version-string-comparison", "lexical-version-comparison/swift.swift"),
    ("python-optional-value-format", "python-optional-value-format.py"),
    ("python-quadratic-string-building", "quadratic-string-building/python.py"),
    ("javascript-quadratic-string-building", "quadratic-string-building/javascript.js"),
    ("java-quadratic-string-building", "quadratic-string-building/java.java"),
    ("javascript-unbounded-concurrent-fanout", "unbounded-concurrency/javascript.js"),
    ("javascript-unbounded-concurrent-fanout", "unbounded-concurrency/typescript.ts"),
    ("python-unbounded-concurrent-fanout", "unbounded-concurrency/python.py"),
    ("go-unbounded-concurrent-fanout", "unbounded-concurrency/go.go"),
    ("raw-html-output", "raw-html-output/javascript.js"),
    ("raw-html-output", "raw-html-output/typescript.ts"),
    ("raw-html-output", "raw-html-output/react.tsx"),
    ("raw-html-output", "raw-html-output/react.jsx"),
    ("raw-html-output", "raw-html-output/vue.vue"),
    ("raw-html-output", "raw-html-output/go.go"),
    ("django-autoescape-disabled-hint", "raw-html-output/django-template.html"),
    ("go-xss-taint", "raw-html-output/go.go"),
    ("python-xss-taint", "raw-html-output/python.py"),
    ("ruby-xss-taint", "raw-html-output/ruby.rb"),
    ("php-xss-taint", "xss/php.php"),
    ("php-xss-taint", "xss/php-safe.php"),
    ("java-xss-taint", "xss/java.java"),
    ("java-raw-html-printer-parameter", "java-raw-html-printer/java.java"),
    ("java-xss-taint", "xss/java-safe.java"),
    ("java-xss-taint", "xss/java-servlet-sources.java"),
    ("java-xss-taint", "xss/java-list-flow.java"),
    ("java-xss-taint", "xss/java-map-flow.java"),
    ("java-xss-taint", "xss/java-wrapper-handler.java"),
    ("csharp-xss-taint", "xss/csharp.cs"),
    ("csharp-xss-taint", "xss/csharp-safe.cs"),
    ("kotlin-xss-taint", "xss/kotlin.kt"),
    ("kotlin-xss-taint", "xss/kotlin-safe.kt"),
    ("rust-xss-taint", "xss/rust.rs"),
    ("rust-xss-taint", "xss/rust-safe.rs"),
    ("swift-xss-taint", "xss/swift.swift"),
    ("swift-xss-taint", "xss/swift-safe.swift"),
    ("swift-xss-taint", "swift-request-body-taint.swift"),
    ("c-xss-taint", "xss/c.c"),
    ("c-xss-taint", "xss/c-safe.c"),
    ("cpp-xss-taint", "xss/cpp.cpp"),
    ("cpp-xss-taint", "xss/cpp-safe.cpp"),
    ("c-xss-taint", "xss/c-separate-header.c"),
    ("cpp-xss-taint", "xss/cpp-separate-header.cpp"),
    ("javascript-xss-taint", "xss/javascript.js"),
    ("javascript-xss-taint", "xss/javascript-safe.js"),
    ("javascript-xss-taint", "xss/typescript.ts"),
    ("javascript-xss-taint", "xss/typescript-safe.ts"),
    ("javascript-xss-taint", "xss/react.jsx"),
    ("javascript-xss-taint", "xss/react-safe.jsx"),
    ("c-memory-unsafe-copy-taint", "c-memory/example.c"),
    ("c-memory-unsafe-copy-taint", "c-memory/example.cpp"),
    ("c-memory-unsafe-copy-taint", "c-memory/safe.c"),
    ("c-memory-unsafe-copy-taint", "c-memory/safe.cpp"),
    ("c-memory-unsafe-copy-taint", "c-memory/tainted-input-unsafe-copy.c"),
    ("c-memory-unsafe-copy-taint", "c-memory/tainted-input-read-sources.c"),
    ("c-memory-unsafe-copy-taint", "c-memory/tainted-input-unsafe-copy.cpp"),
    ("c-unsafe-gets", "c-memory/unsafe-gets.c"),
    ("c-unsafe-gets", "c-memory/unsafe-gets.cpp"),
    ("c-unsafe-gets", "c-memory/safe-gets.c"),
    ("c-unsafe-gets", "c-memory/safe-gets.cpp"),
    ("c-use-after-free-hint", "c-memory/use-after-free.c"),
    ("c-use-after-free-hint", "c-memory/safe-use-after-free.c"),
    ("c-buffer-overflow-taint", "c-memory/unsafe-append.c"),
    ("c-buffer-overflow-taint", "c-memory/safe-append.c"),
    ("c-buffer-overflow-taint", "c-memory/unsafe-format.cpp"),
    ("c-buffer-overflow-taint", "c-memory/safe-format.cpp"),
    ("c-buffer-overflow-taint", "c-memory/tainted-input-overflow.c"),
    ("c-buffer-overflow-taint", "c-memory/tainted-input-overflow.cpp"),
    ("c-buffer-overflow-taint", "c-memory/tainted-input-overflow-control.cpp"),
    ("c-buffer-overflow-taint", "c-memory/tainted-input-bounded.c"),
    ("c-unbounded-scanf-string", "c-memory/unbounded-scanf.c"),
    ("c-unbounded-scanf-string", "c-memory/unbounded-scanf.cpp"),
    ("c-buffer-overflow-taint", "c-memory/unbounded-scanf.cpp"),
    ("python-toctou-path-hint", "toctou/unsafe.py"),
    ("python-toctou-path-hint", "toctou/safe.py"),
    ("python-nosql-injection", "nosql/unsafe.py"),
    ("python-nosql-injection", "nosql/safe.py"),
    ("javascript-nosql-injection", "nosql/unsafe.js"),
    ("javascript-nosql-injection", "nosql/safe.js"),
    ("javascript-nosql-injection", "nosql/static/asset.js"),
    ("javascript-nosql-injection", "nosql/bundled/asset.umd.js"),
    ("javascript-nosql-injection", "nosql/unsafe.ts"),
    ("javascript-nosql-injection", "nosql/safe.ts"),
    ("go-nosql-injection", "nosql/unsafe.go"),
    ("go-nosql-injection", "nosql/safe.go"),
    ("ruby-nosql-injection", "nosql/unsafe.rb"),
    ("ruby-nosql-injection", "nosql/safe.rb"),
    ("php-nosql-injection", "nosql/unsafe.php"),
    ("php-nosql-injection", "nosql/safe.php"),
    ("jvm-nosql-injection", "nosql/unsafe.java"),
    ("jvm-nosql-injection", "nosql/safe.java"),
    ("jvm-nosql-injection", "nosql/unsafe.kt"),
    ("jvm-nosql-injection", "nosql/safe.kt"),
    ("csharp-nosql-injection", "nosql/unsafe.cs"),
    ("csharp-nosql-injection", "nosql/safe.cs"),
    ("rust-nosql-injection", "nosql/unsafe.rs"),
    ("rust-nosql-injection", "nosql/safe.rs"),
    ("c-nosql-injection", "nosql/unsafe.c"),
    ("c-nosql-injection", "nosql/safe.c"),
    ("cpp-nosql-injection", "nosql/unsafe.cpp"),
    ("cpp-nosql-injection", "nosql/safe.cpp"),
    ("swift-nosql-injection", "nosql/unsafe.swift"),
    ("swift-nosql-injection", "nosql/safe.swift"),
    ("python-ldap-injection", "ldap/unsafe.py"),
    ("python-ldap-injection", "ldap/safe.py"),
    ("javascript-ldap-injection", "ldap/unsafe.js"),
    ("javascript-ldap-injection", "ldap/safe.js"),
    ("javascript-ldap-injection", "ldap/unsafe.ts"),
    ("javascript-ldap-injection", "ldap/safe.ts"),
    ("c-ldap-injection", "ldap/unsafe.c"),
    ("c-ldap-injection", "ldap/safe.c"),
    ("cpp-ldap-injection", "ldap/unsafe.cpp"),
    ("cpp-ldap-injection", "ldap/safe.cpp"),
    ("java-jndi-injection", "jndi/unsafe.java"),
    ("java-jndi-injection", "jndi/safe.java"),
    ("java-jndi-injection", "jndi/unsafe.kt"),
    ("java-jndi-injection", "jndi/safe.kt"),
    ("rust-ldap-injection", "ldap/unsafe.rs"),
    ("rust-ldap-injection", "ldap/safe.rs"),
    ("swift-ldap-injection", "ldap/unsafe.swift"),
    ("swift-ldap-injection", "ldap/safe.swift"),
    ("java-xpath-injection", "xpath/unsafe.java"),
    ("java-xpath-injection", "xpath/safe.java"),
    ("java-xpath-injection", "xpath/unsafe.kt"),
    ("java-xpath-injection", "xpath/safe.kt"),
    ("python-xpath-injection", "xpath/unsafe.py"),
    ("ruby-xpath-injection", "xpath/unsafe.rb"),
    ("php-xpath-injection", "xpath/unsafe.php"),
    ("csharp-xpath-injection", "xpath/unsafe.cs"),
    ("javascript-xpath-injection", "xpath/unsafe.js"),
    ("javascript-xpath-injection", "xpath/unsafe.ts"),
    ("go-xpath-injection", "xpath/unsafe.go"),
    ("go-xpath-injection", "xpath/safe.go"),
    ("rust-xpath-injection", "xpath/unsafe.rs"),
    ("rust-xpath-injection", "xpath/safe.rs"),
    ("c-xpath-injection", "xpath/unsafe.c"),
    ("c-xpath-injection", "xpath/safe.c"),
    ("cpp-xpath-injection", "xpath/unsafe.cpp"),
    ("cpp-xpath-injection", "xpath/safe.cpp"),
    ("swift-xpath-injection", "xpath/unsafe.swift"),
    ("swift-xpath-injection", "xpath/safe.swift"),
    ("jvm-ldap-injection", "ldap/unsafe.java"),
    ("jvm-ldap-injection", "ldap/safe.java"),
    ("jvm-ldap-injection", "ldap/unsafe.kt"),
    ("jvm-ldap-injection", "ldap/safe.kt"),
    ("go-ldap-injection", "ldap/unsafe.go"),
    ("go-ldap-injection", "ldap/safe.go"),
    ("csharp-ldap-injection", "ldap/unsafe.cs"),
    ("csharp-ldap-injection", "ldap/safe.cs"),
    ("ruby-ldap-injection", "ldap/unsafe.rb"),
    ("ruby-ldap-injection", "ldap/safe.rb"),
    ("php-ldap-injection", "ldap/unsafe.php"),
    ("php-ldap-injection", "ldap/safe.php"),
    ("csp-weak-policy", "csp/unsafe.html"),
    ("csp-weak-policy", "csp/safe.html"),
    ("session-cookie-insecure-setting", "session/unsafe.py"),
    ("session-cookie-insecure-setting", "session/safe.py"),
    ("x-frame-options-protection-disabled", "clickjacking/unsafe.yaml"),
    ("x-frame-options-protection-disabled", "clickjacking/unsafe.java"),
    ("x-frame-options-protection-disabled", "clickjacking/unsafe-spring-lambda.java"),
    ("x-frame-options-protection-disabled", "clickjacking/safe-spring-lambda.java"),
    ("x-frame-options-protection-disabled", "clickjacking/safe.yaml"),
    ("x-frame-options-protection-disabled", "clickjacking/safe.java"),
    ("python-container-structurally-mutated-during-iteration", "container-mutation/python-positive.py"),
    ("java-saml-signature-validation-disabled", "saml/unsafe.java"),
    ("java-saml-signature-validation-disabled", "saml/safe.kt"),
    ("java-saml-signature-validation-disabled", "saml/unsafe.kt"),
    ("java-saml-signature-validation-disabled", "saml/safe.java"),
    ("go-saml-signature-validation-disabled", "saml/unsafe.go"),
    ("go-saml-signature-validation-disabled", "saml/safe.go"),
    ("go-xml-external-entities-enabled", "go-xml-external-entities-enabled.go"),
    ("python-saml-strict-validation-disabled", "saml/unsafe.py"),
    ("python-saml-strict-validation-disabled", "saml/unsafe-variable.py"),
    ("python-saml-strict-validation-disabled", "saml/safe.py"),
    ("php-saml-strict-validation-disabled", "saml/unsafe.php"),
    ("php-saml-strict-validation-disabled", "saml/safe.php"),
    ("javascript-saml-inresponse-to-disabled", "saml/unsafe.js"),
    ("javascript-saml-inresponse-to-disabled", "saml/safe.js"),
    ("javascript-saml-inresponse-to-disabled", "saml/unsafe.ts"),
    ("javascript-saml-inresponse-to-disabled", "saml/safe.ts"),
    ("cpp-use-after-free-hint", "use-after-free/unsafe.cpp"),
    ("cpp-use-after-free-hint", "use-after-free/safe.cpp"),
    ("c-toctou-path-hint", "toctou/unsafe.c"),
    ("c-toctou-path-hint", "toctou/safe.c"),
    ("c-toctou-path-hint", "toctou/unsafe.cpp"),
    ("c-toctou-path-hint", "toctou/safe.cpp"),
    ("go-toctou-path-hint", "toctou/unsafe.go"),
    ("go-toctou-path-hint", "toctou/safe.go"),
    ("javascript-toctou-path-hint", "toctou/unsafe.js"),
    ("javascript-toctou-path-hint", "toctou/safe.js"),
    ("javascript-toctou-path-hint", "toctou/unsafe.ts"),
    ("javascript-toctou-path-hint", "toctou/safe.ts"),
    ("java-toctou-path-hint", "toctou/unsafe.java"),
    ("java-toctou-path-hint", "toctou/safe.java"),
    ("php-toctou-path-hint", "toctou/unsafe.php"),
    ("php-toctou-path-hint", "toctou/safe.php"),
    ("ruby-toctou-path-hint", "toctou/unsafe.rb"),
    ("ruby-toctou-path-hint", "toctou/safe.rb"),
    ("csharp-toctou-path-hint", "toctou/unsafe.cs"),
    ("csharp-toctou-path-hint", "toctou/safe.cs"),
    ("rust-toctou-path-hint", "toctou/unsafe.rs"),
    ("rust-toctou-path-hint", "toctou/safe.rs"),
    ("kotlin-toctou-path-hint", "toctou/unsafe.kt"),
    ("kotlin-toctou-path-hint", "toctou/safe.kt"),
    ("swift-toctou-path-hint", "toctou/unsafe.swift"),
    ("swift-toctou-path-hint", "toctou/safe.swift"),
    ("c-format-string-taint", "format-string/unsafe.c"),
    ("c-format-string-taint", "format-string/safe.c"),
    ("c-format-string-taint", "format-string/unsafe.cpp"),
    ("c-format-string-taint", "format-string/safe.cpp"),
    ("c-format-string-taint", "format-string/unsafe-read.c"),
    ("c-format-string-taint", "format-string/safe-read.c"),
    ("c-format-string-taint", "format-string/unsafe-read.cpp"),
    ("c-format-string-taint", "format-string/safe-read.cpp"),
    ("c-format-string-taint", "format-string/unsafe-vformat.c"),
    ("c-format-string-taint", "format-string/safe-vformat.cpp"),
    ("python-regex-redos-taint-hint", "redos/unsafe-python.py"),
    ("python-regex-redos-taint-hint", "redos/safe-python.py"),
    ("javascript-regex-redos-taint-hint", "redos/unsafe-javascript.js"),
    ("javascript-regex-redos-taint-hint", "redos/safe-javascript.js"),
    ("javascript-regex-redos-taint-hint", "redos/safe-typescript.ts"),
    ("java-regex-redos-taint-hint", "redos/unsafe-java.java"),
    ("java-regex-redos-taint-hint", "redos/safe-java.java"),
    ("cpp-regex-redos-taint-hint", "redos/unsafe-cpp.cpp"),
    ("cpp-regex-redos-taint-hint", "redos/safe-cpp.cpp"),
    ("csharp-regex-redos-taint-hint", "redos/unsafe-csharp.cs"),
    ("csharp-regex-redos-taint-hint", "redos/safe-csharp.cs"),
    ("kotlin-regex-redos-taint-hint", "redos/unsafe-kotlin.kt"),
    ("kotlin-regex-redos-taint-hint", "redos/safe-kotlin.kt"),
    ("php-regex-redos-taint-hint", "redos/unsafe-php.php"),
    ("php-regex-redos-taint-hint", "redos/safe-php.php"),
    ("ruby-regex-redos-taint-hint", "redos/unsafe-ruby.rb"),
    ("ruby-regex-redos-taint-hint", "redos/safe-ruby.rb"),
    ("swift-regex-redos-taint-hint", "redos/unsafe-swift.swift"),
    ("swift-regex-redos-taint-hint", "redos/safe-swift.swift"),
    ("c-regex-redos-taint-hint", "redos/unsafe-c.c"),
    ("c-regex-redos-taint-hint", "redos/safe-c.c"),
    ("rust-regex-redos-taint-hint", "redos/unsafe-rust.rs"),
    ("rust-regex-redos-taint-hint", "redos/safe-rust.rs"),
    ("command-injection-java-taint-hint", "command-injection-flow/java.java"),
    ("command-injection-go-hint", "command-injection-flow/go.go"),
    ("command-injection-go-hint", "command-injection-flow/go-numeric-safe.go"),
    ("command-injection-ruby-hint", "command-injection-flow/ruby.rb"),
    ("command-injection-php-hint", "command-injection-flow/php.php"),
    ("command-injection-c-hint", "command-injection-flow/c.c"),
    ("command-injection-cpp-hint", "command-injection-flow/cpp.cpp"),
    ("command-injection-csharp-hint", "command-injection-flow/csharp.cs"),
    ("command-injection-swift-hint", "command-injection-flow/swift.swift"),
    ("jwt-algorithm-none", "jwt-algorithm-none/python.py"),
    ("jwt-algorithm-none", "jwt-algorithm-none/javascript.js"),
    ("jwt-algorithm-none", "jwt-algorithm-none/typescript.ts"),
    ("jwt-algorithm-none", "jwt-algorithm-none/go.go"),
    ("jwt-algorithm-none", "jwt-algorithm-none/rust.rs"),
    ("jwt-algorithm-none", "jwt-algorithm-none/java.java"),
    ("jwt-algorithm-none", "jwt-algorithm-none/kotlin.kt"),
    ("jwt-algorithm-none", "jwt-algorithm-none/ruby.rb"),
    ("jwt-algorithm-none", "jwt-algorithm-none/php.php"),
    ("jwt-algorithm-none", "jwt-algorithm-none/c.c"),
    ("jwt-algorithm-none", "jwt-algorithm-none/cpp.cpp"),
    ("jwt-algorithm-none", "jwt-algorithm-none/csharp.cs"),
    ("jwt-algorithm-none", "jwt-algorithm-none/swift.swift"),
    ("jwt-algorithm-none", "jwt-algorithm-none/comments.ts"),
    ("jwt-inline-claims-missing-expiry-hint", "jwt-missing-expiry/python.py"),
    ("jwt-inline-claims-missing-expiry-hint", "jwt-missing-expiry/javascript.js"),
    ("jwt-inline-claims-missing-expiry-hint", "jwt-missing-expiry/typescript.ts"),
    ("jwt-inline-claims-missing-expiry-hint", "jwt-missing-expiry/go.go"),
    ("jwt-inline-claims-missing-expiry-hint", "jwt-missing-expiry/rust.rs"),
    ("jwt-inline-claims-missing-expiry-hint", "jwt-missing-expiry/java.java"),
    ("jwt-inline-claims-missing-expiry-hint", "jwt-missing-expiry/kotlin.kt"),
    ("jwt-inline-claims-missing-expiry-hint", "jwt-missing-expiry/csharp.cs"),
    ("jwt-inline-claims-missing-expiry-hint", "jwt-missing-expiry/kotlin-comment-hidden.kt"),
    ("jwt-inline-claims-missing-expiry-hint", "jwt-missing-expiry/csharp-comment-hidden.cs"),
    ("jwt-inline-claims-missing-expiry-hint", "jwt-missing-expiry/python-comment-hidden.py"),
    ("jwt-inline-claims-missing-expiry-hint", "jwt-missing-expiry/go-comment-hidden.go"),
    ("jwt-inline-claims-missing-expiry-hint", "jwt-missing-expiry/rust-comment-hidden.rs"),
    ("jwt-inline-claims-missing-expiry-hint", "jwt-missing-expiry/ruby-comment-hidden.rb"),
    ("jwt-inline-claims-missing-expiry-hint", "jwt-missing-expiry/php-comment-hidden.php"),
    ("jwt-inline-claims-missing-expiry-hint", "jwt-missing-expiry/ruby.rb"),
    ("jwt-inline-claims-missing-expiry-hint", "jwt-missing-expiry/php.php"),
    ("jwt-inline-claims-missing-expiry-hint", "jwt-missing-expiry/comments.ts"),
    ("jwt-verification-disabled", "jwt-misuse/python.py"),
    ("jwt-token-in-url", "jwt-misuse/python.py"),
    ("jwt-verification-disabled", "jwt-misuse/javascript.js"),
    ("jwt-token-in-url", "jwt-misuse/javascript.js"),
    ("jwt-verification-disabled", "jwt-misuse/typescript.ts"),
    ("jwt-token-in-url", "jwt-misuse/typescript.ts"),
    ("jwt-verification-disabled", "jwt-misuse/go.go"),
    ("jwt-token-in-url", "jwt-misuse/go.go"),
    ("jwt-verification-disabled", "jwt-misuse/rust.rs"),
    ("jwt-token-in-url", "jwt-misuse/rust.rs"),
    ("jwt-verification-disabled", "jwt-misuse/java.java"),
    ("jwt-token-in-url", "jwt-misuse/java.java"),
    ("jwt-verification-disabled", "jwt-misuse/kotlin.kt"),
    ("jwt-token-in-url", "jwt-misuse/kotlin.kt"),
    ("jwt-verification-disabled", "jwt-misuse/ruby.rb"),
    ("jwt-token-in-url", "jwt-misuse/ruby.rb"),
    ("jwt-verification-disabled", "jwt-misuse/php.php"),
    ("jwt-token-in-url", "jwt-misuse/php.php"),
    ("jwt-verification-disabled", "jwt-misuse/c.c"),
    ("jwt-token-in-url", "jwt-misuse/c.c"),
    ("jwt-verification-disabled", "jwt-misuse/cpp.cpp"),
    ("jwt-token-in-url", "jwt-misuse/cpp.cpp"),
    ("jwt-verification-disabled", "jwt-misuse/csharp.cs"),
    ("jwt-token-in-url", "jwt-misuse/csharp.cs"),
    ("jwt-verification-disabled", "jwt-misuse/swift.swift"),
    ("jwt-token-in-url", "jwt-misuse/swift.swift"),
    ("jwt-token-in-url", "jwt-misuse/test-control.spec.ts"),
    ("python-check-then-use-race", "check-then-use/python.py"),
    ("go-check-then-use-race", "check-then-use/go.go"),
    ("c-check-then-use-race", "check-then-use/c.c"),
    ("c-check-then-use-race", "check-then-use/cpp.cpp"),
    ("unsafe-archive-member-name", "unsafe-archive-member-name/python.py"),
    ("unsafe-archive-member-name", "unsafe-archive-member-name/java.java"),
    ("unsafe-archive-member-name", "unsafe-archive-member-name/python-absolute.py"),
    ("unsafe-archive-member-name", "unsafe-archive-member-name/java-absolute.java"),
    ("python-hardcoded-path-separator", "hardcoded-path-separator/python.py"),
    ("go-hardcoded-path-separator", "hardcoded-path-separator/go.go"),
    ("java-hardcoded-path-separator", "hardcoded-path-separator/java.java"),
    ("python-division-truncated-to-int", "integer-parsing-truncation/python.py"),
    ("javascript-parseint-missing-radix", "integer-parsing-truncation/javascript.js"),
    ("python-blocking-call-in-async", "blocking-call-in-async/python.py"),
    ("javascript-blocking-call-in-async", "blocking-call-in-async/javascript.js"),
    ("python-loop-variable-closure-capture", "loop-variable-closure-capture/python.py"),
    ("javascript-loop-variable-closure-capture", "loop-variable-closure-capture/javascript.js"),
    ("go-loop-variable-closure-capture", "loop-variable-closure-capture/go.go"),
    ("sensitive-value-in-logs", "sensitive-value-in-logs/python.py"),
    ("sensitive-value-in-logs", "sensitive-value-in-logs/javascript.js"),
    ("sensitive-value-in-logs", "sensitive-value-in-logs/typescript.ts"),
    ("sensitive-value-in-logs", "sensitive-value-in-logs/go.go"),
    ("sensitive-value-in-logs", "sensitive-value-in-logs/rust.rs"),
    ("sensitive-value-in-logs", "sensitive-value-in-logs/java.java"),
    ("sensitive-value-in-logs", "sensitive-value-in-logs/kotlin.kt"),
    ("sensitive-value-in-logs", "sensitive-value-in-logs/ruby.rb"),
    ("sensitive-value-in-logs", "sensitive-value-in-logs/php.php"),
    ("sensitive-value-in-logs", "sensitive-value-in-logs/c.c"),
    ("sensitive-value-in-logs", "sensitive-value-in-logs/cpp.cpp"),
    ("sensitive-value-in-logs", "sensitive-value-in-logs/csharp.cs"),
    ("sensitive-value-in-logs", "sensitive-value-in-logs/swift.swift"),
    ("python-linear-membership-in-loop", "linear-membership-in-loop/python.py"),
    ("javascript-linear-membership-in-loop", "linear-membership-in-loop/javascript.js"),
    ("javascript-linear-membership-in-loop", "linear-membership-in-loop/typescript.ts"),
    ("python-command-injection", "command-injection/python.py"),
    ("javascript-command-injection", "command-injection/javascript.js"),
    ("javascript-command-injection", "command-injection/typescript.ts"),
    ("rust-command-injection", "command-injection/rust.rs"),
    ("kotlin-command-injection", "command-injection/kotlin.kt"),
    ("kotlin-command-injection", "command-injection/kotlin-web-frameworks.kt"),
    ("test-skipped-without-reason", "skipped-tests/tests.py"),
    ("test-skipped-without-reason", "skipped-tests/tests.js"),
    ("test-skipped-without-reason", "skipped-tests/tests.go"),
    ("test-skipped-without-reason", "skipped-tests/tests.rs"),
    ("test-skipped-without-reason", "skipped-tests/tests.java"),
    ("test-skipped-without-reason", "skipped-tests/tests.kt"),
    ("test-skipped-without-reason", "skipped-tests/tests.cs"),
    ("test-skipped-without-reason", "skipped-tests/tests.rb"),
    ("test-skipped-without-reason", "skipped-tests/tests.php"),
    ("test-skipped-without-reason", "skipped-tests/tests.cpp"),
    ("test-skipped-without-reason", "skipped-tests/tests.c"),
    ("test-skipped-without-reason", "skipped-tests/tests.swift"),
    ("test-skipped-without-reason", "skipped-tests/tests.ts"),
    ("wall-clock-for-duration-or-naive-time", "wall-clock/python.py"),
    ("wall-clock-for-duration-or-naive-time", "wall-clock/javascript.js"),
    ("wall-clock-for-duration-or-naive-time", "wall-clock/typescript.ts"),
    ("wall-clock-for-duration-or-naive-time", "wall-clock/java.java"),
    ("locale-dependent-comparison", "locale-dependent/javascript.js"),
    ("locale-dependent-comparison", "locale-dependent/typescript.ts"),
    ("locale-dependent-comparison", "locale-dependent/python.py"),
    ("python-assert-input-validation", "assert-input/input.py"),
    ("python-exit-in-library-function", "library-exit/python.py"),
    ("python-exit-in-library-function", "library-exit/python-main-control.py"),
    ("go-exit-in-library-function", "library-exit/go.go"),
    ("javascript-exit-in-library-function", "library-exit/javascript.js"),
    ("javascript-exit-in-library-function", "library-exit/typescript.ts"),
    ("go-ignored-error-result", "ignored-errors/go.go"),
    ("rust-ignored-result", "ignored-errors/rust.rs"),
    ("c-ignored-io-result", "ignored-errors/io.c"),
    ("c-ignored-io-result", "ignored-errors/io.cpp"),
    ("blocking-sleep-in-unbounded-loop-python", "unbounded-sleep/example.py"),
    ("blocking-sleep-in-unbounded-loop-javascript", "unbounded-sleep/example.js"),
    ("blocking-sleep-in-unbounded-loop-javascript", "unbounded-sleep/example.ts"),
    ("blocking-sleep-in-unbounded-loop-go", "unbounded-sleep/example.go"),
    ("blocking-sleep-in-unbounded-loop-rust", "unbounded-sleep/example.rs"),
    ("blocking-sleep-in-unbounded-loop-java", "unbounded-sleep/example.java"),
    ("blocking-sleep-in-unbounded-loop-kotlin", "unbounded-sleep/example.kt"),
    ("blocking-sleep-in-unbounded-loop-ruby", "unbounded-sleep/example.rb"),
    ("blocking-sleep-in-unbounded-loop-php", "unbounded-sleep/example.php"),
    ("blocking-sleep-in-unbounded-loop-c", "unbounded-sleep/example.c"),
    ("blocking-sleep-in-unbounded-loop-cpp", "unbounded-sleep/example.cpp"),
    ("blocking-sleep-in-unbounded-loop-csharp", "unbounded-sleep/example.cs"),
    ("blocking-sleep-in-unbounded-loop-swift", "unbounded-sleep/example.swift"),
    ("test-network-or-clock-dependency", "test-clock-network/test_python.py"),
    ("test-network-or-clock-dependency", "test-clock-network/test_javascript.js"),
    ("test-network-or-clock-dependency", "test-clock-network/test_typescript.ts"),
    ("test-network-or-clock-dependency", "test-clock-network/test_go.go"),
    ("test-network-or-clock-dependency", "test-clock-network/test_rust.rs"),
    ("test-network-or-clock-dependency", "test-clock-network/test_java.java"),
    ("test-network-or-clock-dependency", "test-clock-network/test_kotlin.kt"),
    ("test-network-or-clock-dependency", "test-clock-network/test_ruby.rb"),
    ("test-network-or-clock-dependency", "test-clock-network/test_php.php"),
    ("test-network-or-clock-dependency", "test-clock-network/test_c.c"),
    ("test-network-or-clock-dependency", "test-clock-network/test_cpp.cpp"),
    ("test-network-or-clock-dependency", "test-clock-network/test_csharp.cs"),
    ("test-network-or-clock-dependency", "test-clock-network/test_swift.swift"),
    ("test-network-or-clock-dependency", "test-clock-network/ClockTest.java"),
    ("test-network-or-clock-dependency", "test-clock-network/ClockTest.kt"),
    ("test-network-or-clock-dependency", "test-clock-network/ClockTests.cs"),
    ("test-network-or-clock-dependency", "test-clock-network/ClockTest.php"),
    ("test-network-or-clock-dependency", "test-clock-network/ClockTests.swift"),
    ("csharp-binaryformatter-deserialize", "csharp-binaryformatter-deserialize.cs"),
    ("csharp-process-start-command-injection", "csharp-process-start-command-injection.cs"),
    ("go-exec-shell-c-request", "go-exec-shell-c-request.go"),
    ("go-responsewriter-reflected-xss", "go-responsewriter-reflected-xss.go"),
    ("go-template-html-request", "go-template-html-request.go"),
    ("java-object-input-stream-untrusted", "java-object-input-stream-untrusted.java"),
    ("js-child-process-exec-template", "js-child-process-exec-template.js"),
    ("js-eval-express-request", "js-eval-express-request.js"),
    ("js-eval-express-request", "js-eval-express-request/__tests__/eval.test.js"),
    ("js-open-redirect-express", "js-open-redirect-express.js"),
    ("kotlin-runtime-exec-concat", "kotlin-runtime-exec-concat.kt"),
    ("php-include-user-input", "php-include-user-input.php"),
    ("php-shell-exec-user-input", "php-shell-exec-user-input.php"),
    ("php-sql-user-input", "php-sql-user-input.php"),
    ("php-unserialize-user-input", "php-unserialize-user-input.php"),
    ("ruby-marshal-load-untrusted", "ruby-marshal-load-untrusted.rb"),
    ("ruby-shell-command-request", "ruby-shell-command-request.rb"),
    ("ruby-yaml-load-untrusted", "ruby-yaml-unsafe-load-untrusted.rb"),
    ("ruby-yaml-unsafe-load-untrusted", "ruby-yaml-unsafe-load-untrusted.rb"),
    ("rust-command-shell-c-nonliteral", "rust-command-shell-c-nonliteral.rs"),
    ("swift-unarchive-object-insecure", "swift-unarchive-object-insecure.swift"),
    ("ruby-saml-soft-signature-validation", "saml/unsafe-ruby.rb"),
    ("ruby-saml-soft-signature-validation", "saml/safe-ruby.rb"),
]
MARKER_FREE_EXPECTED_LINES = {
    ("vcpkg-floating-dependency-version", "floating-dependency-versions/vcpkg.json"): {8},
}
STANDALONE_COMMENT_NEXT_LINE_RULES = {
    "csharp-binaryformatter-deserialize",
    "csharp-process-start-command-injection",
    "go-exec-shell-c-request",
    "go-responsewriter-reflected-xss",
    "go-template-html-request",
    "java-object-input-stream-untrusted",
    "js-child-process-exec-template",
    "js-eval-express-request",
    "js-open-redirect-express",
    "kotlin-runtime-exec-concat",
    "kotlin-object-input-stream-untrusted",
    "php-include-user-input",
    "php-shell-exec-user-input",
    "php-sql-user-input",
    "ruby-constantize-request",
    "php-unserialize-user-input",
    "ruby-marshal-load-untrusted",
    "ruby-shell-command-request",
    "ruby-yaml-load-untrusted",
    "ruby-yaml-unsafe-load-untrusted",
    "rust-command-shell-c-nonliteral",
    "swift-unarchive-object-insecure",
}


def _marker_comment_is_standalone(line):
    """True when a rule marker occupies a comment-only line before the sink."""
    comment_positions = [position for token in ("//", "#", "/*")
                         if (position := line.find(token)) >= 0]
    if not comment_positions:
        return False
    position = min(comment_positions)
    if line[:position].strip():
        return False
    if line.startswith("/*", position):
        end = line.find("*/", position + 2)
        return end >= 0 and not line[end + 2:].strip()
    return True


def _fixture_languages(fixture_name):
    path = Path(fixture_name)
    if path.name.lower() == ".envrc":
        return {"generic"}
    if path.name.lower() == "dockerfile" or path.name.lower().startswith("dockerfile."):
        return {"dockerfile"}
    return {
        ".c": {"c"},
        ".cc": {"cpp"}, ".cpp": {"cpp"}, ".cxx": {"cpp"},
        ".h": {"cpp"}, ".hh": {"cpp"}, ".hpp": {"cpp"}, ".hxx": {"cpp"},
        ".cs": {"csharp"}, ".go": {"go"}, ".java": {"java"},
        ".js": {"javascript"}, ".jsx": {"javascript"},
        ".mjs": {"javascript"}, ".cjs": {"javascript"},
        ".kt": {"kotlin"}, ".php": {"php"}, ".py": {"python"},
        ".rb": {"ruby"}, ".rs": {"rust"}, ".swift": {"swift"},
        ".ts": {"typescript"}, ".tsx": {"typescript"},
        ".mts": {"typescript"}, ".cts": {"typescript"},
        ".json": {"json"}, ".yaml": {"yaml"}, ".yml": {"yaml"},
        ".tf": {"generic"},
        ".sql": {"generic"}, ".html": {"generic"}, ".htm": {"generic"},
        ".vue": {"generic"}, ".erb": {"generic"},
    }.get(path.suffix.lower(), set())


def test_every_declared_semgrep_language_has_a_positive_fixture():
    languages_by_rule = {
        rule["id"]: set(rule["languages"])
        for rule_file in RULES.glob("*.yaml")
        for rule in yaml.safe_load(rule_file.read_text(encoding="utf-8")).get("rules", [])
    }
    covered = {
        (rule_id, language)
        for rule_id, fixture_name in CASES
        for language in _fixture_languages(fixture_name)
    }
    required = {
        (rule_id, language)
        for rule_id, languages in languages_by_rule.items()
        for language in languages
        if language != "generic"
    }
    assert required <= covered, f"rules lack positive language fixtures: {sorted(required - covered)}"

    # Keep custom-rule coverage aligned with the parser's authoritative list,
    # so a newly supported source language cannot silently ship with zero
    # deterministic-rule fixtures. Headers use C++ in graph.py, matching the
    # parser's C++-superset policy for ambiguous .h files.
    supported = {language for language, _grammar in LANGUAGE_BY_EXTENSION.values()}
    declared = {language for _rule_id, language in required}
    fixture_languages = {language for _rule_id, language in covered}
    assert supported <= declared, f"supported source languages have no Semgrep rule: {sorted(supported - declared)}"
    assert supported <= fixture_languages, (
        f"supported source languages have no positive Semgrep fixture: {sorted(supported - fixture_languages)}"
    )


def test_high_traffic_taint_classes_cover_every_supported_source_language():
    rules = {
        rule["id"]: rule
        for rule_file in RULES.glob("*.yaml")
        for rule in yaml.safe_load(rule_file.read_text(encoding="utf-8")).get("rules", [])
    }
    classes = {
        "SQL injection": lambda rule_id: rule_id.startswith("sql-injection-")
        and not rule_id.startswith("sql-injection-dynamic-sql-"),
        "NoSQL injection": lambda rule_id: rule_id.endswith("-nosql-injection"),
        "command injection": lambda rule_id: "command-injection" in rule_id,
        "SSRF": lambda rule_id: rule_id.startswith("ssrf-"),
        "path traversal": lambda rule_id: rule_id.startswith("path-traversal-")
        and "archive" not in rule_id,
    }
    supported = {language for language, _grammar in LANGUAGE_BY_EXTENSION.values()}
    missing = {}
    for class_name, matches_rule in classes.items():
        taint_languages = {
            language
            for rule_id, rule in rules.items()
            if matches_rule(rule_id) and rule.get("mode") == "taint"
            for language in rule.get("languages", [])
        }
        positive_languages = {
            language
            for rule_id, fixture_name in CASES
            if matches_rule(rule_id)
            and re.search(
                rf"ruleid(?:-next-line)?:\s*{re.escape(rule_id)}\b",
                (FIXTURES / fixture_name).read_text(encoding="utf-8"),
            )
            for language in _fixture_languages(fixture_name)
        }
        missing[class_name] = {
            "taint rules": sorted(supported - taint_languages),
            "positive fixtures": sorted(supported - positive_languages),
        }
    missing = {
        class_name: gaps
        for class_name, gaps in missing.items()
        if gaps["taint rules"] or gaps["positive fixtures"]
    }
    assert not missing, f"high-traffic taint classes lack supported-language coverage: {missing}"

    # Cover raw HTML web responses in all supported languages, using a
    # deliberately narrow CGI contract for C/C++ instead of arbitrary stdout.
    xss_languages = {
        language
        for rule_id, rule in rules.items()
        if rule_id.endswith("-xss-taint") and rule.get("mode") == "taint"
        for language in rule.get("languages", [])
    }
    assert xss_languages == supported, (
        f"XSS taint coverage differs from supported languages: "
        f"missing={sorted(supported - xss_languages)}, "
        f"unexpected={sorted(xss_languages - supported)}"
    )


def test_high_traffic_rules_keep_the_named_framework_request_sources(tmp_path):
    compiled = materialize_semgrep_rules(
        RULES, ROOT / "aletheore" / "static_analysis" / "taint_models.yaml", tmp_path / "compiled-rules"
    )
    rules = {
        rule["id"]: rule
        for rule_file in compiled.glob("*.yaml")
        for rule in yaml.safe_load(rule_file.read_text(encoding="utf-8")).get("rules", [])
    }
    framework_rules = {
        "Flask and Django": {
            "rules": [
                "sql-injection-python-hint", "python-command-injection",
                "ssrf-python-hint", "path-traversal-python-hint",
            ],
            "sources": ["request.args", "request.GET"],
        },
        "Express": {
            "rules": [
                "sql-injection-javascript-hint", "javascript-command-injection",
                "ssrf-javascript-hint", "path-traversal-javascript-hint",
            ],
            "sources": ["$REQ.query"],
        },
        "Spring MVC": {
            "rules": [
                "sql-injection-java-hint", "command-injection-java-taint-hint",
                "ssrf-java-hint", "path-traversal-java-hint",
            ],
            "sources": ["@RequestParam", "@PathVariable"],
        },
        "Rails": {
            "rules": [
                "sql-injection-ruby-hint", "command-injection-ruby-hint",
                "ssrf-ruby-hint", "path-traversal-ruby-hint",
            ],
            "sources": ["params["],
        },
        "PHP": {
            "rules": [
                "sql-injection-php-hint", "command-injection-php-hint",
                "ssrf-php-hint", "path-traversal-php-hint",
                "header-log-injection-php-hint", "open-redirect-php-hint",
                "php-ldap-injection", "php-xss-taint",
            ],
            "sources": ["$_GET", "$_POST", "$_REQUEST"],
        },
        "Swift/Vapor": {
            "rules": [
                "sql-injection-swift-hint", "command-injection-swift-hint",
                "ssrf-swift-hint", "path-traversal-swift-hint",
            ],
            "sources": ["CommandLine.arguments", "queryParameters", "content.decode"],
        },
        "Rust CLI and web request": {
            "rules": [
                "sql-injection-rust-hint", "ssrf-rust-hint",
                "path-traversal-rust-hint",
            ],
            "sources": ["std::env::args", ".uri().query()"],
        },
        "Kotlin/Ktor and Spring": {
            "rules": [
                "sql-injection-kotlin-hint", "ssrf-kotlin-hint",
                "path-traversal-kotlin-hint",
            ],
            "sources": ["call.receiveText", "@RequestParam", "@RequestBody"],
        },
        "Gin": {
            "rules": [
                "sql-injection-go-hint", "command-injection-go-hint",
                "ssrf-go-hint", "path-traversal-go-hint",
            ],
            "sources": ["$CTX.Query", "$CTX.Param", "$CTX.DefaultQuery"],
        },
    }
    missing = {}
    for framework, requirement in framework_rules.items():
        for rule_id in requirement["rules"]:
            rule = rules[rule_id]
            source_text = yaml.safe_dump(rule.get("pattern-sources", []), sort_keys=True)
            absent = [source for source in requirement["sources"] if source not in source_text]
            if absent:
                missing[rule_id] = {"framework": framework, "sources": absent}
    assert not missing, f"high-traffic taint models lost framework sources: {missing}"

    for rule_id in (
        "sql-injection-python-hint",
        "python-command-injection",
        "ssrf-python-hint",
        "path-traversal-python-hint",
    ):
        source_text = yaml.safe_dump(rules[rule_id].get("pattern-sources", []), sort_keys=True)
        required_flask_sources = ["request.values", "request.values[", "request.args", "request.form"]
        absent = [source for source in required_flask_sources if source not in source_text]
        assert not absent, f"{rule_id} lost Flask request sources: {absent}"

    for rule_id in ("ssrf-python-hint", "path-traversal-python-hint"):
        source_text = yaml.safe_dump(rules[rule_id].get("pattern-sources", []), sort_keys=True)
        assert "request.get_json" in source_text, f"{rule_id} lost Flask JSON source"

    drf_rule_ids = (
        "sql-injection-python-hint",
        "python-command-injection",
        "ssrf-python-hint",
        "path-traversal-python-hint",
        "python-xss-taint",
        "python-nosql-injection",
        "header-log-injection-python-hint",
    )
    for rule_id in drf_rule_ids:
        source_text = yaml.safe_dump(rules[rule_id].get("pattern-sources", []), sort_keys=True)
        assert "request.data" in source_text or "$REQ.data" in source_text, (
            f"{rule_id} lost Django REST Framework request.data source"
        )

    spring_ssrf_sources = yaml.safe_dump(
        rules["ssrf-java-hint"].get("pattern-sources", []), sort_keys=True
    )
    assert "@RequestHeader" in spring_ssrf_sources
    assert "@CookieValue" in spring_ssrf_sources
    assert "@RequestBody" in spring_ssrf_sources


def test_sql_taint_rules_declare_numeric_sanitizers(tmp_path):
    compiled = materialize_semgrep_rules(
        RULES, ROOT / "aletheore" / "static_analysis" / "taint_models.yaml", tmp_path / "compiled-rules"
    )
    rules = {
        rule["id"]: rule
        for rule_file in compiled.glob("*.yaml")
        for rule in yaml.safe_load(rule_file.read_text(encoding="utf-8")).get("rules", [])
        if rule.get("mode") == "taint"
        and rule["id"].startswith("sql-injection-")
        and "dynamic-sql-" not in rule["id"]
    }
    missing = sorted(
        rule_id for rule_id, rule in rules.items()
        if not rule.get("pattern-sanitizers")
    )
    assert not missing, f"SQL taint rules need explicit numeric sanitizer models: {missing}"


def test_command_taint_rules_materialize_numeric_sanitizers(tmp_path):
    compiled = materialize_semgrep_rules(
        RULES,
        ROOT / "aletheore" / "static_analysis" / "taint_models.yaml",
        tmp_path / "compiled-rules",
    )
    rules = {
        rule["id"]: rule
        for rule_file in compiled.glob("*.yaml")
        for rule in yaml.safe_load(rule_file.read_text(encoding="utf-8")).get("rules", [])
        if rule.get("mode") == "taint" and "command-injection" in rule["id"]
    }
    # This rule treats Process.Start's executable-name fields as sinks. A
    # numeric parse is not a safe sanitizer there: it can still select an
    # attacker-chosen executable. Keep the rule's direct/safe controls rather
    # than applying a global sanitizer that would hide that case.
    sanitizer_exceptions = {"csharp-process-start-command-injection"}
    missing = sorted(
        rule_id for rule_id, rule in rules.items()
        if not rule.get("pattern-sanitizers") and rule_id not in sanitizer_exceptions
    )
    assert not missing, f"command taint rules need explicit safe sanitizer models: {missing}"


def test_security_rules_have_machine_readable_cwe_metadata():
    # This broad review hint does not map cleanly to one CWE without claiming
    # a specific weakness the matched write does not prove.
    cwe_exceptions = {"python-global-home-write"}
    missing = []
    for path in sorted(RULES.glob("*.yaml")):
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        for rule in document.get("rules", []):
            if rule.get("metadata", {}).get("category") != "security":
                continue
            cwe = rule.get("metadata", {}).get("cwe")
            if not cwe and rule["id"] not in cwe_exceptions:
                missing.append(rule["id"])
            elif cwe:
                cwes = cwe if isinstance(cwe, list) else [cwe]
                if not cwes or any(not re.fullmatch(r"CWE-\d+", str(item)) for item in cwes):
                    missing.append(f"{rule['id']} (non-canonical CWE: {cwe!r})")
    assert not missing, f"security rules need canonical CWE metadata: {missing}"


def test_audited_security_rules_keep_safe_controls_in_each_fixture_language():
    required = {}
    safe = {}
    for rule_id, fixture_name in CASES:
        if not any(fnmatch.fnmatchcase(rule_id, pattern) for pattern in AUDITED_SECURITY_RULE_PATTERNS):
            continue
        fixture = FIXTURES / fixture_name
        languages = _fixture_languages(fixture_name)
        source = fixture.read_text(encoding="utf-8")
        if re.search(rf"ruleid(?:-next-line)?:\s*{re.escape(rule_id)}\b", source):
            required.setdefault(rule_id, set()).update(languages)
        if re.search(rf"\bok:\s*{re.escape(rule_id)}\b", source):
            safe.setdefault(rule_id, set()).update(languages)

    missing = {
        rule_id: sorted(languages - safe.get(rule_id, set()))
        for rule_id, languages in required.items()
        if languages - safe.get(rule_id, set())
    }
    assert not missing, f"audited security rules lack safe controls by language: {missing}"


def test_security_rules_have_safe_controls_for_every_fixture_language():
    rules = {
        rule["id"]: rule
        for rule_file in RULES.glob("*.yaml")
        for rule in yaml.safe_load(rule_file.read_text(encoding="utf-8")).get("rules", [])
    }
    # Native graph candidates participate in the fixture matrix without a
    # Semgrep YAML declaration. Keep their security classification here so
    # the same positive/safe-control audit covers both engines.
    rules["java-raw-html-printer-parameter"] = {"metadata": {"category": "security"}}
    broad_hint_exceptions = {
        # A committed tfvars/state file is sensitive by file type, not by an
        # unsafe syntax; image decode and home writes need context the rule
        # intentionally cannot infer. Keep all three detailed-view hints.
        "terraform-state-or-tfvars-file",
        "unbounded-image-decode",
        "python-global-home-write",
        # A syntax-only unserialize match cannot establish attacker control;
        # the dedicated taint rule proves request-to-sink flow.
        "php-unsafe-deserialization",
    }
    positive_languages = {}
    safe_languages = {}
    for rule_id, fixture_name in CASES:
        if rules[rule_id].get("metadata", {}).get("category") != "security":
            continue
        source = (FIXTURES / fixture_name).read_text(encoding="utf-8")
        languages = _fixture_languages(fixture_name)
        if re.search(rf"ruleid(?:-next-line)?:\s*{re.escape(rule_id)}\b", source):
            positive_languages.setdefault(rule_id, set()).update(languages)
        if re.search(rf"\bok:\s*{re.escape(rule_id)}\b", source):
            safe_languages.setdefault(rule_id, set()).update(languages)

    assert all(rules[rule_id].get("metadata", {}).get("hint") is True for rule_id in broad_hint_exceptions)
    missing = {
        rule_id: sorted(languages - safe_languages.get(rule_id, set()))
        for rule_id, languages in positive_languages.items()
        if rule_id not in broad_hint_exceptions
        and languages - safe_languages.get(rule_id, set())
    }
    assert not missing, f"security fixtures lack same-language safe controls: {missing}"


def test_money_as_float_hint_has_positive_fixture_for_every_supported_language():
    fixture_languages = {
        language
        for rule_id, fixture_name in CASES
        if rule_id == "money-as-binary-float-hint"
        for language in _fixture_languages(fixture_name)
    }
    supported = {language for language, _grammar in LANGUAGE_BY_EXTENSION.values()}
    assert supported <= fixture_languages, (
        f"money-as-float hint lacks fixtures for: {sorted(supported - fixture_languages)}"
    )


def test_every_rule_has_severity_fix_guidance_and_bug_class_reference():
    rules = [
        rule
        for rule_file in RULES.glob("*.yaml")
        for rule in yaml.safe_load(rule_file.read_text(encoding="utf-8")).get("rules", [])
    ]
    assert len(rules) == 519
    for rule in rules:
        metadata = rule.get("metadata") or {}
        assert rule.get("severity") in {"ERROR", "WARNING", "INFO"}, rule.get("id")
        fix = metadata.get("fix")
        assert isinstance(fix, str) and fix.strip() and "\n" not in fix, rule.get("id")
        references = metadata.get("references")
        assert isinstance(references, list) and references, rule.get("id")
        assert all(
            isinstance(reference, str) and reference.startswith(("https://", "http://"))
            for reference in references
        ), rule.get("id")


def test_explicit_cwe_references_are_exposed_as_structured_metadata():
    rules = [
        rule
        for rule_file in RULES.glob("*.yaml")
        for rule in yaml.safe_load(rule_file.read_text(encoding="utf-8")).get("rules", [])
    ]
    for rule in rules:
        metadata = rule.get("metadata") or {}
        referenced = {
            f"CWE-{number}"
            for reference in metadata.get("references", [])
            for number in re.findall(
                r"https?://cwe\.mitre\.org/data/definitions/(\d+)\.html", reference
            )
        }
        if referenced:
            declared = metadata.get("cwe")
            declared_ids = set(re.findall(r"CWE-\d+", str(declared)))
            assert referenced <= declared_ids, rule.get("id")


def test_rules_without_flow_proof_are_classified_as_review_hints():
    rules = [
        rule
        for rule_file in RULES.glob("*.yaml")
        for rule in yaml.safe_load(rule_file.read_text(encoding="utf-8")).get("rules", [])
    ]
    hint_ids = {
        rule["id"]
        for rule in rules
        if (rule.get("metadata") or {}).get("hint") is True
    }
    expected_families = (
        "sort-inside-loop",
        "regex-catastrophic-backtracking",
        "whole-file-read",
        "unbounded-recursion",
        "unsynchronized-lazy-init",
        "file-read-in-loop",
        "parse-inside-loop",
        "unbounded-collection-growth",
        "linear-membership-in-loop",
        "quadratic-string-building",
    )
    for family in expected_families:
        assert any(family in rule_id for rule_id in hint_ids), family
    for rule_id in (
        "python-yaml-alias-bomb",
        "python-set-intersection-hint",
        "python-slice-skips-first-element",
        "python-partial-fallback-return",
        "python-relative-path-not-normalized",
        "python-optional-value-format",
        "request-size-limit-not-obvious",
        "sql-select-without-limit",
        "sql-select-star",
        "python-check-then-act-map-update",
        "java-check-then-act-map-update",
        "money-as-binary-float-hint",
    ):
        assert rule_id in hint_ids, rule_id
    assert all(
        (rule.get("metadata") or {}).get("confidence") in {"LOW", "MEDIUM"}
        for rule in rules
        if rule["id"] in hint_ids
    )


def test_php_unserialize_syntax_match_is_a_low_confidence_hint():
    rules = {
        rule["id"]: rule
        for path in RULES.glob("*.yaml")
        for rule in yaml.safe_load(path.read_text(encoding="utf-8")).get("rules", [])
    }
    syntax_rule = rules["php-unsafe-deserialization"]
    assert syntax_rule["severity"] == "INFO"
    assert syntax_rule["metadata"]["confidence"] == "LOW"
    assert syntax_rule["metadata"]["hint"] is True

    flow_rule = rules["php-unserialize-user-input"]
    assert flow_rule["mode"] == "taint"
    assert flow_rule["severity"] == "ERROR"


def test_syntax_only_deserialization_rules_are_medium_confidence_candidates():
    rule_ids = {
        "python-unsafe-deserialization",
        "java-unsafe-deserialization",
        "csharp-unsafe-deserialization",
        "ruby-unsafe-deserialization",
        "swift-unarchive-object-insecure",
    }
    rules = {
        rule["id"]: rule
        for path in RULES.glob("*.yaml")
        for rule in yaml.safe_load(path.read_text(encoding="utf-8")).get("rules", [])
    }
    for rule_id in rule_ids:
        rule = rules[rule_id]
        assert rule["severity"] == "WARNING", rule_id
        assert rule["metadata"]["confidence"] == "MEDIUM", rule_id
        assert rule["metadata"].get("hint") is not True, rule_id



@pytest.mark.skipif(shutil.which("semgrep") is None, reason="optional Semgrep binary is not installed")
def test_all_deterministic_rules_match_only_their_marked_lines(tmp_path):
    scan_fixtures = tmp_path / "fixtures"
    shutil.copytree(FIXTURES, scan_fixtures)
    compiled_rules = materialize_semgrep_rules(
        RULES,
        ROOT / "aletheore" / "static_analysis" / "taint_models.yaml",
        tmp_path / "compiled-rules",
        combined_config=True,
    )
    env = dict(os.environ)
    env.pop("SEMGREP_APP_TOKEN", None)
    env.update(
        {
            "SEMGREP_ENABLE_VERSION_CHECK": "0",
            "SEMGREP_LOG_FILE": str(tmp_path / "semgrep.log"),
            "SEMGREP_SETTINGS_FILE": str(tmp_path / "settings.yml"),
            "XDG_CACHE_HOME": str(tmp_path / "cache"),
        }
    )
    if "SSL_CERT_FILE" not in env:
        import certifi

        env["SSL_CERT_FILE"] = certifi.where()
    result = subprocess.run(
        [
            shutil.which("semgrep"),
            "scan",
            "--config",
            str(compiled_rules.with_suffix(".yaml")),
            "--metrics=off",
            "--disable-version-check",
            "--strict",
            "--jobs",
            "4",
            "--timeout",
            "10",
            "--timeout-threshold",
            "3",
            "--json",
            str(scan_fixtures),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        payload = {}
    assert result.returncode == 0, (
        f"semgrep exited {result.returncode}; errors={payload.get('errors')}; stderr={result.stderr}"
    )
    assert payload["errors"] == []

    # These are production result filters, not hypothetical sanitizer models:
    # Semgrep cannot prove the resolved Python path and Java constant-branch
    # conditions on its own. Apply the same conservative post-filters used by
    # check_semgrep before comparing effective findings with fixture markers.
    from aletheore.static_analysis.semgrep_scanner import (
        _filter_proven_dead_java_findings,
        _filter_proven_python_path_containment_findings,
    )
    from aletheore.static_analysis.java_recursion_filter import filter_proven_java_overload_recursion
    from aletheore.static_analysis.swift_recursion_filter import filter_proven_swift_overload_recursion
    from aletheore.static_analysis.go_ssrf_filter import filter_go_ssrf_non_http_get_findings

    payload["results"] = _filter_proven_dead_java_findings(payload["results"], scan_fixtures)
    payload["results"] = _filter_proven_python_path_containment_findings(payload["results"], scan_fixtures)
    payload["results"] = filter_proven_java_overload_recursion(payload["results"], scan_fixtures)
    payload["results"] = filter_proven_swift_overload_recursion(payload["results"], scan_fixtures)
    payload["results"] = filter_go_ssrf_non_http_get_findings(payload["results"], scan_fixtures)
    # Keep cross-file proof results after local-only filters: a stronger graph
    # source-to-sink proof must not be erased by a weaker single-file pass.
    from aletheore.static_analysis.java_graph_taint import java_graph_xss_findings, java_raw_html_printer_findings

    payload["results"].extend(java_graph_xss_findings(scan_fixtures))
    payload["results"].extend(
        {
            **item,
            "path": str(scan_fixtures / item["path"]),
        }
        for item in java_raw_html_printer_findings(scan_fixtures)
    )
    from aletheore.static_analysis.jwt_expiry_scanner import check_jwt_expiry_comments

    payload["results"].extend(
        {
            "check_id": f"aletheore.{item['rule_id']}",
            "path": str(scan_fixtures / item["path"]),
            "start": {"line": item["line"], "col": 1},
            "end": {"line": item["line"], "col": 2},
            "extra": {
                "severity": "INFO",
                "message": item["message"],
                "metadata": {
                    "category": "security",
                    "cwe": item["cwe"],
                    "confidence": item["confidence"],
                    "hint": True,
                },
            },
        }
        for item in check_jwt_expiry_comments(scan_fixtures).get("findings", [])
    )

    safe_controls = set()
    for rule_id, fixture_name in CASES:
        fixture = FIXTURES / fixture_name
        lines = fixture.read_text(encoding="utf-8").splitlines()
        for index, line in enumerate(lines):
            if not re.search(rf"\bok:\s*{re.escape(rule_id)}\b", line):
                continue
            safe_line = index + (2 if _marker_comment_is_standalone(line) else 1)
            safe_controls.add((fixture_name, rule_id, safe_line))

    unsafe_controls = set()
    for item in payload["results"]:
        rule_id = item["check_id"].rsplit(".", 1)[-1]
        fixture_name = Path(item["path"]).resolve().relative_to(scan_fixtures.resolve()).as_posix()
        matched = (fixture_name, rule_id, item["start"]["line"])
        if matched in safe_controls:
            unsafe_controls.add(matched)
    assert not unsafe_controls, f"findings hit explicit safe controls: {sorted(unsafe_controls)}"

    sql_dynamic_rule_ids = {
        "sql-injection-dynamic-sql-execute-immediate-hint",
        "sql-injection-dynamic-sql-exec-concat-hint",
        "sql-injection-dynamic-sql-prepare-concat-hint",
    }
    unexpected_sql_file_targets = [
        item["path"]
        for item in payload["results"]
        if item["check_id"].rsplit(".", 1)[-1] in sql_dynamic_rule_ids
        and Path(item["path"]).suffix.lower() not in {".sql", ".psql", ".pgsql", ".plsql", ".ddl", ".dml"}
    ]
    assert not unexpected_sql_file_targets, (
        f"SQL procedural rules matched non-SQL files: {sorted(unexpected_sql_file_targets)}"
    )

    expected = set()
    fixtures_by_rule = {}
    for rule_id, fixture_name in CASES:
        fixtures_by_rule.setdefault(rule_id, set()).add(fixture_name)
        fixture = FIXTURES / fixture_name
        lines = fixture.read_text(encoding="utf-8").splitlines()
        expected.update(
            (rule_id, fixture_name, line_number)
            for line_number in MARKER_FREE_EXPECTED_LINES.get((rule_id, fixture_name), set())
        )
        expected.update(
            (
                rule_id,
                fixture_name,
                index
                + (
                    2
                    if f"ruleid-next-line: {rule_id}" in line
                    or (
                        rule_id in STANDALONE_COMMENT_NEXT_LINE_RULES
                        and _marker_comment_is_standalone(line)
                    )
                    or (
                        fixture_name == "java-runtime-exec-command-injection.java"
                        and f"ruleid: {rule_id}" in line
                        and line.lstrip().startswith("//")
                    )
                    else 1
                ),
            )
            for index, line in enumerate(lines)
            if f"ruleid: {rule_id}" in line or f"ruleid-next-line: {rule_id}" in line
        )

    declared_rule_ids = {
        rule_id
        for rule_file in RULES.glob("*.yaml")
        for rule_id in re.findall(
            r"^\s*-?\s*id:\s*([\w-]+)\s*$",
            rule_file.read_text(encoding="utf-8"),
            re.MULTILINE,
        )
    }
    # Native AST candidates participate in the same marked-line precision
    # gate even though they are not materialized as Semgrep YAML rules.
    declared_rule_ids.add("java-raw-html-printer-parameter")
    fixture_rule_ids = set(fixtures_by_rule)
    expected_rule_ids = {rule_id for rule_id, _, _ in expected}
    assert fixture_rule_ids == declared_rule_ids, (
        f"fixture catalog mismatch: missing={sorted(declared_rule_ids - fixture_rule_ids)}; "
        f"unknown={sorted(fixture_rule_ids - declared_rule_ids)}"
    )
    assert expected_rule_ids == declared_rule_ids, (
        f"rules without an expected positive fixture: {sorted(declared_rule_ids - expected_rule_ids)}"
    )

    actual = set()
    for item in payload["results"]:
        rule_id = item["check_id"].rsplit(".", 1)[-1]
        fixture_name = Path(item["path"]).resolve().relative_to(scan_fixtures.resolve()).as_posix()
        if rule_id in fixtures_by_rule and fixture_name in fixtures_by_rule[rule_id]:
            actual.add((rule_id, fixture_name, item["start"]["line"]))

    cache_hits = [
        item for item in payload["results"]
        if item["check_id"].rsplit(".", 1)[-1] == "python-unbounded-lru-cache"
        and Path(item["path"]).resolve().relative_to(scan_fixtures.resolve()).as_posix()
        == "python-unbounded-lru-cache.py"
    ]
    assert len(cache_hits) == 2, "each unbounded cache decorator should produce one finding"

    assert actual == expected, (
        f"missing findings: {sorted(expected - actual)}; "
        f"unexpected findings: {sorted(actual - expected)}"
    )
    assert expected
