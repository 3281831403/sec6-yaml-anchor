"""Anchor and merge-key expansion for a restricted YAML subset."""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping

_ANCHOR_RE = re.compile(r"^&([A-Za-z_][A-Za-z0-9_.-]*)(?:\s+(.*))?$")
_ALIAS_RE = re.compile(r"^\*([A-Za-z_][A-Za-z0-9_.-]*)$")
_FLOW_RE = re.compile(r"^\[(.*)\]$")
_INT_RE = re.compile(r"^[+-]?[0-9]+$")
_INDENT = 2


class _YamlError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _limits(policy):
    if policy is None:
        policy = {}
    if not isinstance(policy, Mapping):
        raise ValueError("policy must be a mapping")
    depth = policy.get("max_depth", 8)
    nodes = policy.get("max_nodes", 256)
    for label, value in (("max_depth", depth), ("max_nodes", nodes)):
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise ValueError(label + " must be a positive integer")
    return {"max_depth": depth, "max_nodes": nodes}


def _strip_comment(text):
    quote = None
    for pos, char in enumerate(text):
        if quote is not None:
            if char == quote:
                quote = None
            continue
        if char in "\"'":
            quote = char
        elif char == "#" and (pos == 0 or text[pos - 1] in " \t"):
            return text[:pos].rstrip()
    return text


def _lines(text):
    rows = []
    for raw in text.splitlines():
        if "\t" in raw:
            raise _YamlError("syntax", "tab characters are not allowed")
        content = _strip_comment(raw.strip())
        if not content:
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if indent % _INDENT:
            raise _YamlError("syntax", "indentation must use two spaces")
        rows.append((indent, content))
    return rows


def _scalar(text):
    if not text:
        return None
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    lowered = text.lower()
    if lowered in ("null", "~"):
        return None
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if _INT_RE.match(text):
        return int(text, 10)
    return text


def _split_key(text):
    quote = None
    for pos, char in enumerate(text):
        if quote is not None:
            if char == quote:
                quote = None
            continue
        if char in "\"'":
            quote = char
        elif char == ":":
            key = text[:pos].strip()
            if not key:
                raise _YamlError("syntax", "empty key")
            return key, text[pos + 1 :]
    raise _YamlError("syntax", "missing key separator")


def _resolve_alias(ref, anchors):
    match = _ALIAS_RE.match(ref)
    if match is None:
        raise _YamlError("syntax", "malformed alias")
    name = match.group(1)
    if name not in anchors:
        raise _YamlError("undefined-alias", "alias refers to an unknown anchor")
    return copy.deepcopy(anchors[name])


def _merge_source(ref, anchors):
    value = _resolve_alias(ref, anchors)
    if not isinstance(value, dict):
        raise _YamlError("bad-merge", "merge source must be a mapping")
    return value


def _parse_merge(rest, anchors):
    if not rest:
        raise _YamlError("bad-merge", "merge key needs a source")
    if rest.startswith("["):
        match = _FLOW_RE.match(rest)
        if match is None:
            raise _YamlError("syntax", "malformed merge list")
        parts = [part.strip() for part in match.group(1).split(",") if part.strip()]
        if not parts:
            raise _YamlError("bad-merge", "merge list is empty")
        return [_merge_source(part, anchors) for part in parts]
    return [_merge_source(rest, anchors)]


def _parse_seq(rows, index, indent):
    items = []
    while index < len(rows) and rows[index][0] == indent:
        content = rows[index][1]
        if not content.startswith("-"):
            break
        body = content[1:].strip()
        if not body:
            raise _YamlError("syntax", "sequence items must be scalars")
        items.append(_scalar(body))
        index += 1
    if index < len(rows) and rows[index][0] > indent:
        raise _YamlError("syntax", "unexpected indentation")
    return items, index


def _parse_node(rows, index, indent, anchors):
    if rows[index][1].startswith("-"):
        return _parse_seq(rows, index, indent)
    return _parse_map(rows, index, indent, anchors)


def _parse_map(rows, index, indent, anchors):
    own = {}
    merges = []
    while index < len(rows):
        line_indent, content = rows[index]
        if line_indent != indent:
            break
        if content.startswith("-"):
            raise _YamlError("syntax", "mapping and sequence are mixed")
        key, rest = _split_key(content)
        index += 1
        rest = rest.strip()
        if key == "<<":
            merges.extend(_parse_merge(rest, anchors))
            continue
        if key in own:
            raise _YamlError("duplicate-key", "duplicate key")
        anchor = None
        if rest.startswith("&"):
            match = _ANCHOR_RE.match(rest)
            if match is None:
                raise _YamlError("syntax", "malformed anchor")
            anchor = match.group(1)
            rest = (match.group(2) or "").strip()
        if not rest:
            if index < len(rows) and rows[index][0] > indent:
                value, index = _parse_node(rows, index, rows[index][0], anchors)
            else:
                value = None
        elif rest.startswith("*"):
            value = _resolve_alias(rest, anchors)
        else:
            if index < len(rows) and rows[index][0] > indent:
                raise _YamlError("syntax", "scalar value followed by a block")
            value = _scalar(rest)
        if anchor is not None:
            anchors[anchor] = value
        own[key] = value
    if index < len(rows) and rows[index][0] > indent:
        raise _YamlError("syntax", "unexpected indentation")
    # Earlier merge sources win over later ones, and the mapping's own keys
    # win over every merged source regardless of where ``<<`` was written.
    result = {}
    for source in merges:
        for name, value in source.items():
            if name not in result:
                result[name] = copy.deepcopy(value)
    for name, value in own.items():
        result[name] = value
    return result, index


def _depth(node):
    if isinstance(node, dict):
        return 1 + max((_depth(value) for value in node.values()), default=0)
    if isinstance(node, list):
        return 1 + max((_depth(item) for item in node), default=0)
    return 1


def _size(node):
    if isinstance(node, dict):
        return 1 + sum(_size(value) for value in node.values())
    if isinstance(node, list):
        return 1 + sum(_size(item) for item in node)
    return 1


def _check_limits(value, limits):
    if _depth(value) > limits["max_depth"]:
        raise _YamlError("too-deep", "document is nested too deeply")
    if _size(value) > limits["max_nodes"]:
        raise _YamlError("too-many-nodes", "document expands to too many nodes")


def load(text, policy=None):
    """Read a restricted YAML document, expanding anchors and merges."""
    if not isinstance(text, str):
        raise ValueError("document must be text")
    limits = _limits(policy)
    rows = _lines(text)
    if not rows:
        return None
    if rows[0][0] != 0:
        raise _YamlError("syntax", "document must start at column zero")
    value, index = _parse_node(rows, 0, 0, {})
    if index != len(rows):
        raise _YamlError("syntax", "unexpected content")
    _check_limits(value, limits)
    return value


def scan(text, policy=None):
    """Return the problem codes of a document without raising."""
    try:
        load(text, policy)
    except _YamlError as exc:
        return sorted({exc.code})
    return []
