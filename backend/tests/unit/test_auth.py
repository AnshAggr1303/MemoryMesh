"""Task 7.5: key parsing and lookup (pure) and how scripts find their key. No DB."""

import pytest

from app.api.deps import client_key, parse_api_keys, workspace_for_key


@pytest.mark.case("AUTH-KEY-PICKS-WORKSPACE")
def test_parse_api_keys_maps_each_key_to_its_workspace() -> None:
    assert parse_api_keys("k1:A,k2:B") == {"k1": "A", "k2": "B"}, "key -> workspace"


@pytest.mark.case("AUTH-KEY-PICKS-WORKSPACE")
def test_parse_api_keys_skips_blank_entries_and_trims_whitespace() -> None:
    assert parse_api_keys(" k1:A , ,k2:B,") == {"k1": "A", "k2": "B"}, "blanks are skipped"


@pytest.mark.case("AUTH-MISSING-KEY-401")
def test_parse_api_keys_of_an_empty_string_is_no_keys() -> None:
    assert parse_api_keys("") == {}, "no keys configured parses to an empty mapping"


@pytest.mark.case("AUTH-KEY-PICKS-WORKSPACE")
@pytest.mark.parametrize("raw", ["nocolon", "k1:A,broken", ":A", "k1:", ":"])
def test_parse_api_keys_rejects_a_malformed_entry(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_api_keys(raw)


@pytest.mark.case("AUTH-KEY-PICKS-WORKSPACE")
def test_workspace_for_key_returns_the_workspace_of_a_known_key() -> None:
    assert workspace_for_key("k2", {"k1": "A", "k2": "B"}) == "B", "the key decides the workspace"


@pytest.mark.case("AUTH-WRONG-KEY-401")
@pytest.mark.parametrize("given", ["nope", "K1", "k1 ", "k"])
def test_workspace_for_key_is_none_for_an_unknown_key(given: str) -> None:
    assert workspace_for_key(given, {"k1": "A"}) is None, "unknown key must not map to a workspace"


@pytest.mark.case("AUTH-MISSING-KEY-401")
@pytest.mark.parametrize("given", [None, ""])
def test_workspace_for_key_is_none_for_a_missing_or_empty_key(given: str | None) -> None:
    assert workspace_for_key(given, {"k1": "A"}) is None, "missing key must not map to a workspace"


@pytest.mark.case("AUTH-MISSING-KEY-401")
def test_workspace_for_key_with_no_configured_keys_fails_closed() -> None:
    assert workspace_for_key("anything", {}) is None, "no keys configured: nobody gets in"
    assert workspace_for_key(None, {}) is None


@pytest.mark.case("AUTH-CLIENT-KEY-FROM-ENV")
def test_client_key_prefers_memorymesh_api_key() -> None:
    env = {"MEMORYMESH_API_KEY": "mine", "MEMORYMESH_API_KEYS": "k1:default"}
    assert client_key(env) == "mine", "an explicit single key wins"


@pytest.mark.case("AUTH-CLIENT-KEY-FROM-ENV")
def test_client_key_falls_back_to_first_default_workspace_key() -> None:
    env = {"MEMORYMESH_API_KEYS": "k1:other,k2:default,k3:default"}
    assert client_key(env, workspace="default") == "k2", "first key of the default workspace"


@pytest.mark.case("AUTH-CLIENT-KEY-FROM-ENV")
def test_client_key_honours_the_workspace_argument() -> None:
    assert client_key({"MEMORYMESH_API_KEYS": "k1:A,k2:B"}, workspace="B") == "k2"


@pytest.mark.case("AUTH-CLIENT-KEY-FROM-ENV")
@pytest.mark.parametrize(
    "env", [{}, {"MEMORYMESH_API_KEYS": "k1:other"}, {"MEMORYMESH_API_KEYS": ""}]
)
def test_client_key_without_any_usable_key_names_the_variable_to_set(env: dict[str, str]) -> None:
    with pytest.raises(RuntimeError, match="MEMORYMESH_API_KEY"):
        client_key(env, workspace="default")
