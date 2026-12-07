"""Tests for account storage, password hashing/rules, and session stamps."""

import pytest

from moot.gateway import accounts
from moot.gateway.accounts import AccountError, LoginTaken, PasswordRules
from moot.world import DB, Store

PASSWORD = "correct horse battery staple"


@pytest.fixture
def store():
    with Store(":memory:", clock=lambda: 1234.5) as store:
        yield store


def test_an_account_is_created_and_found_by_login_and_by_id(store):
    account = accounts.create_account(store, "Alice", PASSWORD, 7)
    assert account == {
        "id": account["id"],
        "obj": 7,
        "login": "Alice",
        "password_hash": account["password_hash"],
        "created_at": 1234.5,
        "last_seen": None,  # unset until first connection
        "accepted_at": None,  # unset when no terms are configured
        "accepted_terms_hash": None,
        "disabled_reason": None,  # account is active
    }
    assert store.account_by_login("Alice") == account
    assert store.account_by_id(account["id"]) == account
    assert store.account_by_login("Bob") is None
    assert store.account_by_id(account["id"] + 1) is None


def test_the_password_is_kept_only_as_a_salted_hash(store):
    account = accounts.create_account(store, "Alice", PASSWORD, 7)
    assert PASSWORD not in account["password_hash"]
    assert account["password_hash"].startswith("scrypt$")
    # Identical passwords produce different salted hashes.
    assert accounts.hash_password(PASSWORD) != accounts.hash_password(PASSWORD)


def test_verify_takes_the_right_password_and_refuses_a_wrong_one(store):
    account = accounts.create_account(store, "Alice", PASSWORD, 7)
    assert accounts.verify(store, "Alice", PASSWORD) == account
    assert accounts.verify(store, "Alice", PASSWORD.upper()) is None
    assert accounts.verify(store, "Alice", "") is None
    assert accounts.verify(store, "Nobody", PASSWORD) is None


def test_logins_are_case_insensitive(store):
    account = accounts.create_account(store, "Alice", PASSWORD, 7)
    assert store.account_by_login("ALICE") == account
    assert accounts.verify(store, "aLiCe", PASSWORD) == account
    assert account["login"] == "Alice"  # preserves original login casing


def test_a_duplicate_login_is_refused_in_any_case(store):
    accounts.create_account(store, "Alice", PASSWORD, 7)
    with pytest.raises(LoginTaken):
        accounts.create_account(store, "alice", "another password", 8)
    assert store.create_account("ALICE", accounts.hash_password(PASSWORD), 8) is None
    assert accounts.verify(store, "alice", "another password") is None
    assert accounts.verify(store, "alice", PASSWORD)["obj"] == 7


def test_a_password_matches_through_unicode_normalisation(store):
    accounts.create_account(store, "Alice", "café au lait", 7)  # é composed
    assert accounts.verify(store, "Alice", "café au lait") is not None  # decomposed e + combining acute


@pytest.mark.parametrize(
    "login", ["", "a", "1alice", "_alice", "al ice", "alice!", "x" * 25, "émile", "alice\n"]
)
def test_a_login_must_be_a_short_word(store, login):
    with pytest.raises(AccountError):
        accounts.create_account(store, login, PASSWORD, 7)
    assert store.account_by_login(login) is None


@pytest.mark.parametrize(
    "password, error",
    [
        ("", "At least 10 characters."),
        ("short", "At least 10 characters."),
        ("ninechars", "At least 10 characters."),  # default minimum length is 10
        ("x" * 1025, "A password is at most 1024 characters."),
    ],
)
def test_a_password_must_be_10_to_1024_characters_by_default(store, password, error):
    with pytest.raises(AccountError) as refused:
        accounts.create_account(store, "Alice", password, 7)
    assert str(refused.value) == error
    assert store.account_by_login("Alice") is None
    accounts.create_account(store, "Alice", "tencharsok", 7)


AT_EIGHT = PasswordRules(min_length=8)  # lowest min_length so blocklist triggers


@pytest.mark.parametrize(
    "login, password",
    [
        ("Alice", "password"),
        ("Alice", "Password123"),
        ("Alice", "12345678"),
        ("Alice", "ILOVEYOU"),
        ("Alice", "\uff50\uff41\uff53\uff53\uff57\uff4f\uff52\uff44"),  # full-width characters
        ("Alice", "........"),
        ("Alexander", "alexander"),
    ],
)
def test_a_password_anyone_would_guess_is_refused(login, password):
    with pytest.raises(AccountError, match="Choose another"):
        accounts.check_new_password(password, login, AT_EIGHT)


@pytest.mark.parametrize(
    "rules, password, classes",
    [
        (PasswordRules(12, 3), "lower and UPPER", 3),  # space counts as a symbol class
        (PasswordRules(12, 3), "lowerandupperONLY", 2),
        (PasswordRules(10, 4), "Abcdefgh1!", 4),
        (PasswordRules(10, 4), "abcdefgh1!", 3),
        (
            PasswordRules(10, 2),
            "\u65e5\u672c\u8a9e\u306e\u30d1\u30b9\u30ef\u30fc\u30c9\u3067\u3059",
            1,
        ),  # caseless letters count as lowercase
        (PasswordRules(10, 2), "\u65e5\u672c\u8a9e\u306e\u30d1\u30b9\u30ef\u30fc\u30c9\u3067\u30591", 2),
        (
            PasswordRules(10, 1),
            "\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669\u0660",
            1,
        ),  # Unicode decimal digits
    ],
)
def test_a_world_may_ask_for_classes_of_character(rules, password, classes):
    assert accounts.classes_of(password) == classes
    if classes >= rules.classes and len(password) >= rules.min_length:
        accounts.check_new_password(password, "Alice", rules)
    else:
        with pytest.raises(AccountError) as refused:
            accounts.check_new_password(password, "Alice", rules)
        assert str(refused.value) == rules.text()


def test_the_rules_say_themselves_in_words():
    assert PasswordRules().text() == "At least 10 characters."
    assert (
        PasswordRules(12, 3).text()
        == "At least 12 characters, with 3 of: lowercase, uppercase, digits, symbols."
    )
    assert PasswordRules(8, 1).to_json() == {"min_length": 8, "classes": 1}
    with pytest.raises(AccountError, match="At least 16 characters"):
        accounts.check_new_password("fifteen chars!!", None, PasswordRules(16))


def test_the_worlds_rules_are_its_meta_or_else_the_defaults():
    db = DB()
    assert accounts.password_rules(db) == PasswordRules(10, 0)
    db.set_meta("password_min_length", 12)
    db.set_meta("password_classes", 3)
    assert accounts.password_rules(db) == PasswordRules(12, 3)
    for length, classes in [(7, 5), (129, -1), (True, True), ("12", "3"), (12.0, 3.0), (None, None)]:
        db.set_meta("password_min_length", length)
        db.set_meta("password_classes", classes)
        assert accounts.password_rules(db) == PasswordRules(10, 0), (length, classes)


@pytest.mark.parametrize("value", [7, 129, True, 10.0, "10", None])
def test_a_least_length_is_8_to_128(value):
    with pytest.raises(ValueError, match="from 8 to 128"):
        accounts.check_min_length(value)
    assert [accounts.check_min_length(n) for n in (8, 128)] == [8, 128]


@pytest.mark.parametrize("value", [-1, 5, False, 2.0, "2", None])
def test_classes_are_0_to_4(value):
    with pytest.raises(ValueError, match="from 0 to 4"):
        accounts.check_classes(value)
    assert [accounts.check_classes(n) for n in (0, 4)] == [0, 4]


@pytest.mark.parametrize(
    "password_hash",
    ["", "plain", "md5$abc", "scrypt$16384$8$1$!!!$!!!", "scrypt$3$8$1$AAAA$AAAA", "scrypt$x$8$1$AAAA$AAAA"],
)
def test_a_hash_that_does_not_parse_matches_nothing(password_hash):
    assert accounts.check_password(password_hash, PASSWORD) is False
    assert accounts.check({"password_hash": password_hash}, PASSWORD) is None


def test_the_session_stamp_changes_with_the_password(store):
    account = accounts.create_account(store, "Alice", PASSWORD, 7)
    other = accounts.create_account(store, "Bob", PASSWORD, 8)
    assert accounts.session_stamp(account) == accounts.session_stamp(store.account_by_id(account["id"]))
    assert accounts.session_stamp(account) != accounts.session_stamp(other)


def test_an_account_without_a_password_matches_none_and_has_a_stamp_of_its_own(tmp_path):
    with Store(tmp_path / "one.sqlite", clock=lambda: 10.0) as one, Store(tmp_path / "two.sqlite") as two:
        alice = one.create_account("Alice", None, 7)
        for password in (PASSWORD, "", "None"):
            assert accounts.check(alice, password) is None
            assert accounts.verify(one, "alice", password) is None
        stamp = accounts.session_stamp(alice)
        assert stamp == accounts.session_stamp(one.account_by_id(alice["id"]))
        # First accounts in two different worlds share ID 1 but differ in creation timestamp.
        assert stamp != accounts.session_stamp(two.create_account("Alice", None, 7))
        # Setting an initial password invalidates earlier passwordless sessions.
        assert one.set_password(alice["id"], accounts.hash_password(PASSWORD), None)
        assert accounts.session_stamp(one.account_by_id(alice["id"])) != stamp
        assert accounts.verify(one, "alice", PASSWORD)["id"] == alice["id"]


def test_accounts_are_kept_in_the_file(tmp_path):
    path = tmp_path / "world.sqlite"
    with Store(path) as store:
        account = accounts.create_account(store, "Alice", PASSWORD, 7)
    with Store(path) as store:
        assert accounts.verify(store, "ALICE", PASSWORD) == account
