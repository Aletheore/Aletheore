from pathlib import Path

import pytest

from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
from aletheore.static_analysis.security_race_scanner import check_security_race_hints


_ROUTES = [
    ("python", ".py", "def update(account, amount):\n    if account.balance >= amount:\n        account.balance -= amount\n", "update"),
    ("javascript", ".js", "function update(account, amount) { if (account.balance >= amount) { account.balance -= amount; } }\n", "update"),
    ("typescript", ".ts", "function update(account: Account, amount: number) { if (account.balance >= amount) { account.balance -= amount; } }\n", "update"),
    ("go", ".go", "package routes\nfunc update(account Account, amount int) { if account.Balance >= amount { account.Balance -= amount } }\n", "update"),
    ("rust", ".rs", "fn update(account: &mut Account, amount: i64) { if account.balance >= amount { account.balance -= amount; } }\n", "update"),
    ("java", ".java", "class Routes { void update(Account account, int amount) { if (account.balance >= amount) { account.balance -= amount; } } }\n", "update"),
    ("kotlin", ".kt", "class Routes { fun update(account: Account, amount: Int) { if (account.balance >= amount) { account.balance -= amount } } }\n", "update"),
    ("ruby", ".rb", "def update(account, amount)\n  if account.balance >= amount\n    account.balance -= amount\n  end\nend\n", "update"),
    ("php", ".php", "<?php function update($account, $amount) { if ($account->balance >= $amount) { $account->balance -= $amount; } }\n", "update"),
    ("c", ".c", "void update(Account account, int amount) { if (account.balance >= amount) { account.balance -= amount; } }\n", "update"),
    ("cpp", ".cpp", "void update(Account account, int amount) { if (account.balance >= amount) { account.balance -= amount; } }\n", "update"),
    ("csharp", ".cs", "class Routes { void Update(Account account, int amount) { if (account.Balance >= amount) { account.Balance -= amount; } } }\n", "Update"),
    ("swift", ".swift", "func update(account: Account, amount: Int) { if account.balance >= amount { account.balance -= amount } }\n", "update"),
]


@pytest.mark.parametrize("language,extension,source,handler", _ROUTES)
def test_sensitive_state_check_then_update_is_detected_in_all_supported_languages(
    tmp_path: Path, language: str, extension: str, source: str, handler: str
):
    assert language in {item[0] for item in LANGUAGE_BY_EXTENSION.values()}
    relative = f"routes{extension}"
    (tmp_path / relative).write_text(source, encoding="utf-8")

    result = check_security_race_hints(tmp_path, [{
        "method": "POST", "path": "/accounts/{account_id}/debit", "file": relative,
        "line": 1, "handler": handler,
    }])

    assert len(result["findings"]) == 1, (language, result)
    finding = result["findings"][0]
    assert finding["rule_id"] == "route-sensitive-state-check-then-update"
    assert finding["cwe"] == ["CWE-362"]
    assert finding["confidence"] == "LOW"
    assert finding["hint"] is True
    assert result["tools_skipped"] == []


@pytest.mark.parametrize(
    "source,handler",
    [
        (
            "from contextlib import nullcontext\n"
            "def update(account, amount, lock):\n"
            "    with lock:\n"
            "        if account.balance >= amount:\n"
            "            account.balance -= amount\n",
            "update",
        ),
        (
            "class Routes { synchronized void update(Account account, int amount) { "
            "if (account.balance >= amount) { account.balance -= amount; } } }\n",
            "update",
        ),
        (
            "from django.db import transaction\n"
            "@transaction.atomic\n"
            "def update(account, amount):\n"
            "    if account.balance >= amount:\n"
            "        account.balance -= amount\n",
            "update",
        ),
        (
            "import org.springframework.transaction.annotation.Transactional;\n"
            "class Routes { @Transactional void update(Account account, int amount) { "
            "if (account.balance >= amount) { account.balance -= amount; } } }\n",
            "update",
        ),
    ],
)
def test_visible_python_and_java_lock_scopes_suppress_race_hint(tmp_path, source, handler):
    extension = ".py" if source.startswith(("from contextlib", "from django")) else ".java"
    relative = f"routes{extension}"
    (tmp_path / relative).write_text(source, encoding="utf-8")

    result = check_security_race_hints(tmp_path, [{
        "method": "POST", "path": "/accounts/debit", "file": relative,
        "line": 1, "handler": handler,
    }])

    assert result["findings"] == []


@pytest.mark.parametrize("language,extension,source,handler", _ROUTES)
def test_atomic_state_update_without_prior_sensitive_check_stays_quiet(
    tmp_path: Path, language: str, extension: str, source: str, handler: str
):
    del source
    if language == "python":
        safe = "def update(account, amount):\n    account.debit_if_available(amount)\n"
    elif language == "javascript":
        safe = "function update(account, amount) { account.debitIfAvailable(amount); }\n"
    elif language == "typescript":
        safe = "function update(account: Account, amount: number) { account.debitIfAvailable(amount); }\n"
    elif language == "go":
        safe = "package routes\nfunc update(account Account, amount int) { account.DebitIfAvailable(amount) }\n"
    elif language == "rust":
        safe = "fn update(account: &mut Account, amount: i64) { account.debit_if_available(amount); }\n"
    elif language == "java":
        safe = "class Routes { void update(Account account, int amount) { account.debitIfAvailable(amount); } }\n"
    elif language == "kotlin":
        safe = "class Routes { fun update(account: Account, amount: Int) { account.debitIfAvailable(amount) } }\n"
    elif language == "ruby":
        safe = "def update(account, amount)\n  account.debit_if_available(amount)\nend\n"
    elif language == "php":
        safe = "<?php function update($account, $amount) { $account->debitIfAvailable($amount); }\n"
    elif language == "c":
        safe = "void update(Account account, int amount) { debit_if_available(&account, amount); }\n"
    elif language == "cpp":
        safe = "void update(Account account, int amount) { account.debitIfAvailable(amount); }\n"
    elif language == "csharp":
        safe = "class Routes { void Update(Account account, int amount) { account.DebitIfAvailable(amount); } }\n"
    else:
        safe = "func update(account: Account, amount: Int) { account.debitIfAvailable(amount) }\n"
    relative = f"routes{extension}"
    (tmp_path / relative).write_text(safe, encoding="utf-8")

    result = check_security_race_hints(tmp_path, [{
        "method": "POST", "path": "/accounts/{account_id}/debit", "file": relative,
        "line": 1, "handler": handler,
    }])

    assert result["findings"] == [], (language, result)


@pytest.mark.parametrize(
    "extension,source,handler",
    [
        (
            ".py",
            "def delete_account(user, account):\n"
            "    if user.is_admin:\n"
            "        account.delete()\n",
            "delete_account",
        ),
        (
            ".js",
            "function deleteAccount(user, account) { "
            "if (user.isAdmin) { account.delete(); } }\n",
            "deleteAccount",
        ),
    ],
)
def test_sensitive_authorization_check_then_action_is_reported(tmp_path, extension, source, handler):
    relative = f"routes{extension}"
    (tmp_path / relative).write_text(source, encoding="utf-8")

    result = check_security_race_hints(tmp_path, [{
        "method": "DELETE", "path": "/accounts/{account_id}",
        "file": relative, "line": 1, "handler": handler,
    }])

    assert len(result["findings"]) == 1
    assert "action:delete" in result["findings"][0]["message"]


def test_sensitive_authorization_check_without_mutation_stays_quiet(tmp_path):
    relative = "routes.py"
    (tmp_path / relative).write_text(
        "def detail(user):\n"
        "    if user.is_admin:\n"
        "        logger.info('authorized')\n",
        encoding="utf-8",
    )

    result = check_security_race_hints(tmp_path, [{
        "method": "GET", "path": "/account", "file": relative,
        "line": 1, "handler": "detail",
    }])

    assert result["findings"] == []


def test_comment_claiming_lock_does_not_suppress_unprotected_python_race(tmp_path):
    relative = "routes.py"
    (tmp_path / relative).write_text(
        "def update(account, amount):\n"
        "    with ordinary_context():  # no lock or transaction is held\n"
        "        if account.balance >= amount:\n"
        "            account.balance -= amount\n",
        encoding="utf-8",
    )

    result = check_security_race_hints(tmp_path, [{
        "method": "POST", "path": "/accounts/debit", "file": relative,
        "line": 1, "handler": "update",
    }])

    assert len(result["findings"]) == 1


def test_lock_argument_to_unrelated_context_manager_does_not_prove_atomicity(tmp_path):
    relative = "routes.py"
    (tmp_path / relative).write_text(
        "def update(account, amount, lock):\n"
        "    with ordinary_context(lock):\n"
        "        if account.balance >= amount:\n"
        "            account.balance -= amount\n",
        encoding="utf-8",
    )

    result = check_security_race_hints(tmp_path, [{
        "method": "POST", "path": "/accounts/debit", "file": relative,
        "line": 1, "handler": "update",
    }])

    assert len(result["findings"]) == 1
