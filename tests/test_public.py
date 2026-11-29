"""Public smoke tests for anchored configuration loading."""

from __future__ import annotations

import pytest

from yamlguard import load


def test_merge_keeps_the_local_value() -> None:
    text = (
        "base: &base\n"
        "  cpu: 1\n"
        "  memory: 256\n"
        "worker:\n"
        "  <<: *base\n"
        "  cpu: 2\n"
    )
    assert load(text)["worker"] == {"cpu": 2, "memory": 256}


def test_aliases_expand_to_independent_values() -> None:
    text = "base: &base\n  k: 1\nleft: *base\nright: *base\n"
    document = load(text)
    document["left"]["k"] = 9
    assert document["right"]["k"] == 1


def test_hash_inside_quotes_is_content() -> None:
    assert load('note: "release # 12"\n')["note"] == "release # 12"


def test_scalars_are_typed_and_comments_stripped() -> None:
    document = load("port: 8080 # public\nreplicas: 3\nenabled: true\n")
    assert document == {"port": 8080, "replicas": 3, "enabled": True}
    assert load("tag: C#\n")["tag"] == "C#"


def test_duplicate_keys_are_rejected() -> None:
    with pytest.raises(ValueError):
        load("a: 1\na: 2\n")