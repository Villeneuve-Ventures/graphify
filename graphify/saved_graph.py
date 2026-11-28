"""Receipts for the graph.json bytes returned by native saved-graph readers."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path


class GraphIntegrityError(ValueError):
    """The saved graph cannot be admitted under its publication receipt."""


_MARKER = "graphify_integrity"
_FORK_MARKER = "_graphify_protocol"
_SCHEMA = 1
_RECEIPT_LIMIT = 16 * 1024
RECEIPT_NAME = ".graphify_integrity.json"


def _receipt_path(path: Path) -> Path:
    if path.name.casefold() == "graph.json":
        return path.with_name(RECEIPT_NAME)
    return path.with_name(f".{path.name}{RECEIPT_NAME}")


def is_managed_graph_path(path: str | Path) -> bool:
    """Identify the canonical graph artifact, including its symlink aliases."""
    requested = Path(path)
    return any(p.name.casefold() == "graph.json" for p in (requested, requested.resolve()))


def _location(path: Path) -> Path:
    requested = path.parent.resolve() / path.name
    real = requested.resolve()
    receipt = _receipt_path(requested)
    if requested != real and (receipt.exists() or receipt.is_symlink()):
        raise GraphIntegrityError(f"saved graph integrity: {requested} was replaced by a symlink")
    return real


def _read_receipt(path: Path) -> dict | None:
    receipt = _receipt_path(path)
    try:
        info = receipt.lstat()
    except FileNotFoundError:
        return None
    try:
        if not stat.S_ISREG(info.st_mode) or info.st_size > _RECEIPT_LIMIT:
            raise ValueError("receipt must be a small regular file")
        with receipt.open("rb") as f:
            raw = f.read(_RECEIPT_LIMIT + 1)
        if len(raw) > _RECEIPT_LIMIT:
            raise ValueError("receipt exceeds size limit")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("receipt must contain an object")
        return data
    except (OSError, ValueError, RecursionError) as exc:
        raise GraphIntegrityError(f"saved graph integrity: invalid receipt {receipt}") from exc


def _identity(path: Path) -> list[str | int]:
    info = path.parent.stat()
    return [str(path.parent), info.st_dev, info.st_ino, os.path.normcase(path.name).casefold()]


def read_graph_snapshot(path: str | Path, *, object_hook=None, allow_oversized_legacy: bool = False) -> dict:
    """Load the observed graph bytes and verify any managed-graph receipt.

    Legacy graphs without a receipt or watermark still load. A managed graph
    must match the receipt's canonical output location, directory identity and
    SHA-256, and a managed marker without a receipt fails closed. Raises
    GraphIntegrityError on an invalid pair and normal file or JSON errors for
    unreadable legacy input. Reads and validation never create receipts.
    """
    from graphify.security import _max_graph_file_bytes, check_graph_file_size_cap

    real = _location(Path(path))
    receipt = _read_receipt(real)
    try:
        if not stat.S_ISREG(real.lstat().st_mode):
            raise ValueError(f"graph file {real} must be a regular file")
        if receipt is not None or not allow_oversized_legacy:
            check_graph_file_size_cap(real)
            with real.open("rb") as f:
                cap = _max_graph_file_bytes()
                # Read from the verified descriptor, with the configured cap
                # as an upper bound even if the file grew after the path stat.
                size = os.fstat(f.fileno()).st_size
                payload = f.read(min(cap, size) + 1)
            if len(payload) > cap:
                raise ValueError(f"graph file {real} exceeds {cap:_d}-byte cap")
            if len(payload) != size:
                raise ValueError(f"graph file {real} changed size during read")
        else:
            payload = real.read_bytes()
    except (OSError, ValueError) as exc:
        if receipt is None:
            raise
        raise GraphIntegrityError(f"saved graph integrity: cannot read {real} ({exc})") from exc
    if receipt is not None and (
        type(receipt.get("schema")) is not int
        or receipt["schema"] != _SCHEMA
        or receipt.get("output_identity") != _identity(real)
        or receipt.get("sha256") != hashlib.sha256(payload).hexdigest()
    ):
        raise GraphIntegrityError(f"saved graph integrity: receipt does not match {real}")
    try:
        document = payload.decode("utf-8")
        del payload
        data = json.loads(document, object_hook=object_hook)
        if not isinstance(data, dict):
            raise ValueError(f"expected a saved graph object in {real}")
    except (ValueError, RecursionError) as exc:
        if receipt is None:
            raise
        raise GraphIntegrityError(f"saved graph integrity: malformed managed graph {real}") from exc
    metadata = data.get("graph")
    if isinstance(metadata, dict) and _FORK_MARKER in metadata:
        raise GraphIntegrityError(f"saved graph integrity: {real} requires fork transaction admission")
    if receipt is None and _MARKER in data:
        raise GraphIntegrityError(f"saved graph integrity: receipt is missing for {real}")
    if receipt is not None and (type(data.get(_MARKER)) is not int or data[_MARKER] != _SCHEMA):
        raise GraphIntegrityError(f"saved graph integrity: invalid graph marker in {real}")
    data.pop(_MARKER, None)
    return data


def check_graph_predecessor(path: str | Path) -> None:
    """Refuse a corrupt or missing previously managed graph before publishing.

    A nonexistent output and a legacy file without a marker remain admissible
    as predecessors. Callers apply their existing legacy parse/shrink policy.
    """
    real = _location(Path(path))
    receipt = _read_receipt(real)
    if receipt is None and not real.is_file():
        return
    try:
        read_graph_snapshot(path, allow_oversized_legacy=True)
    except GraphIntegrityError:
        raise
    except (OSError, ValueError, RecursionError):
        # The legacy shrink/force policy is the caller's decision. A receipt
        # already present is independent evidence that the predecessor is managed.
        if receipt is not None:
            raise GraphIntegrityError(f"saved graph integrity: invalid predecessor {real}")


def publish_graph_json(path: str | Path, data: dict, *, ensure_ascii: bool = True) -> None:
    """Publish compact graph JSON and then its exact-byte integrity receipt.

    Revalidate any managed predecessor before the write. Each replacement is
    atomic where the filesystem supports rename. The pair can be unavailable
    after interruption or overlapping writes, and readers refuse a mismatch.
    This is an unkeyed consistency check over graph.json only.
    """
    from graphify.paths import _atomic_replace, _write_json_payload, write_json_atomic

    real = _location(Path(path))
    real.parent.mkdir(parents=True, exist_ok=True)
    identity = _identity(real)
    digest = hashlib.sha256()

    class DigestWriter:
        def __init__(self, stream):
            self.stream = stream

        def write(self, text: str) -> None:
            self.stream.write(text)
            digest.update(text.encode("utf-8"))

    def write_graph(stream):
        _write_json_payload(
            DigestWriter(stream), {_MARKER: _SCHEMA, **{k: v for k, v in data.items() if k != _MARKER}},
            indent=None, ensure_ascii=ensure_ascii, separators=(",", ":"),
        )
        check_graph_predecessor(path)
        if _location(Path(path)) != real or _identity(real) != identity:
            raise GraphIntegrityError(f"saved graph integrity: output changed while writing {real}")

    _atomic_replace(real, write_graph)
    write_json_atomic(_receipt_path(real), {
        "schema": _SCHEMA, "output_identity": identity, "sha256": digest.hexdigest(),
    }, compact=True)
