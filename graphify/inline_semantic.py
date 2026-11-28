"""Collect the stock skill's inline semantic responses before graph publication."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import uuid
from pathlib import Path

from graphify.cache import load_cached, save_cached
from graphify.detect import DOC_EXTENSIONS, IMAGE_EXTENSIONS

_BATCH = ".graphify_inline_batch.json"
_DIRECT = ".graphify_inline_results.json"
_SERIAL = ".graphify_completed_chunks.json"
_OUTPUT = ".graphify_semantic.json"
_RECORDS = ("nodes", "edges", "hyperedges")
_CHUNK_NAME = re.compile(r"\.graphify_chunk_[0-9]+\.json")


def _read_json(path: Path):
    def unique_object(pairs):
        obj = {}
        for name, value in pairs:
            if name in obj:
                raise ValueError(f"Duplicate JSON key in {path.name}: {name}")
            obj[name] = value
        return obj

    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected a regular result file: {path.name}")
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)


def _publish_text(path: Path, content: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _source_root(out: Path) -> Path:
    return Path((out / ".graphify_root").read_text(encoding="utf-8-sig").strip()).resolve(strict=True)


def _source_snapshot(path: Path, root: Path) -> dict:
    if not path.is_relative_to(root) or not path.resolve(strict=True).is_relative_to(root):
        raise ValueError(f"Semantic input is outside the scan root: {path}")
    if not path.is_file():
        raise ValueError(f"Semantic input is not a regular file: {path}")
    suffix = path.suffix.lower()
    with path.open("rb") as stream:
        if suffix in DOC_EXTENSIONS:
            raw = stream.read()
            return {"sha256": hashlib.sha256(raw).hexdigest(), "unit": "lines",
                    "count": len(raw.splitlines())}
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if suffix in IMAGE_EXTENSIONS:
        return {"sha256": digest, "unit": "image", "count": 1}
    # PDFs, office documents and remote document links require host readers.
    # Their coverage is not verifiable from local text bytes alone.
    return {"sha256": digest, "unit": "host", "count": None}


def _cached_result(path: Path, root: Path, out: Path, prompt: str, kind: str, snapshot: dict):
    if snapshot["unit"] == "host":
        return None
    try:
        hit = load_cached(
            path, root=root, kind=kind, cache_root=out.parent, prompt=prompt,
            salt=snapshot["sha256"], allow_legacy=False, allow_completed_empty=True,
        )
        if not isinstance(hit, dict) or hit.get("complete_source") is not True:
            return None
        return _records(hit, {str(path)})
    except (TypeError, ValueError):
        return None


def prepare_inline_semantic(out: Path, spec: Path, *, deep: bool = False) -> None:
    """Prepare fresh B0 state using the detector and trusted root sidecars.

    B0 clears any preceding inline results and intermediate semantic output.
    It writes a batch identifier, source byte observations, prompt identity,
    cached records and a text list of the sources still needing extraction.
    The deep option uses the separate semantic-deep cache namespace.
    Invalid or unreadable inputs raise before a new batch becomes available.
    """
    for name in (_BATCH, _DIRECT, _SERIAL, _OUTPUT, ".graphify_uncached.txt"):
        (out / name).unlink(missing_ok=True)
    for path in out.glob(".graphify_chunk_*.json"):
        if _CHUNK_NAME.fullmatch(path.name):
            path.unlink()

    root = _source_root(out)
    detect = _read_json(out / ".graphify_detect.json")
    raw_files = (f for kind in ("document", "paper", "image") for f in detect["files"].get(kind, []))
    files = dict.fromkeys(str(Path(os.path.abspath(root / f))) for f in raw_files)
    prompt_bytes = spec.read_bytes()
    prompt = prompt_bytes.decode("utf-8")
    kind = "semantic-deep" if deep else "semantic"
    batch = {
        "batch_id": uuid.uuid4().hex,
        "root": str(root),
        "prompt": hashlib.sha256(prompt_bytes).hexdigest(),
        "kind": kind,
        "uncached": {},
        "hits": {},
        "cached": {name: [] for name in _RECORDS},
    }
    for name in files:
        path = Path(name)
        snapshot = _source_snapshot(path, root)
        hit = _cached_result(path, root, out, prompt, kind, snapshot)
        if hit is None:
            batch["uncached"][name] = snapshot
        else:
            batch["hits"][name] = snapshot
            for key in _RECORDS:
                batch["cached"][key].extend(hit[key])
    _publish_text(out / ".graphify_uncached.txt", "\n".join(batch["uncached"]))
    _publish_text(out / _BATCH, json.dumps(batch, ensure_ascii=False))
    print(f"Cache: {len(batch['hits'])} files hit, {len(batch['uncached'])} files need extraction")


def _current_chunks(out: Path, batch: dict, allow_serial: bool) -> list:
    direct = out / _DIRECT
    if os.path.lexists(direct):
        envelope = _read_json(direct)
    elif allow_serial and os.path.lexists(out / _SERIAL):
        manifest = _read_json(out / _SERIAL)
        names = _batch_chunks(manifest, batch["batch_id"])
        if (any(not isinstance(name, str) or not _CHUNK_NAME.fullmatch(name) for name in names)
                or len(names) != len(set(names))):
            raise ValueError("Serial result manifest must list unique numbered chunk filenames")
        chunks = [_read_json(out / name) for name in names]
        for chunk in chunks:
            if not isinstance(chunk, dict) or chunk.get("batch_id") != batch["batch_id"]:
                raise ValueError("Numbered chunk belongs to a different B0 batch")
        return chunks
    elif batch["uncached"]:
        raise ValueError("Missing current inline results")
    else:
        return []
    return _batch_chunks(envelope, batch["batch_id"])


def _batch_chunks(envelope, batch_id: str) -> list:
    if (not isinstance(envelope, dict) or envelope.get("batch_id") != batch_id
            or not isinstance(envelope.get("chunks"), list)):
        raise ValueError("Result envelope must contain the current B0 batch ID and a chunk list")
    return envelope["chunks"]


def _source_list(value, label: str) -> set[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError(f"{label} must be a list of source paths")
    result = set(value)
    if len(result) != len(value):
        raise ValueError(f"{label} contains a duplicate source path")
    return result


def _records(result: dict, allowed: set[str]) -> dict[str, list[dict]]:
    grouped = {}
    for key in _RECORDS:
        records = result.get(key, []) if key == "hyperedges" else result.get(key)
        if not isinstance(records, list):
            raise ValueError(f"Result must contain a {key} list")
        for record in records:
            if not isinstance(record, dict) or record.get("_partial"):
                raise ValueError(f"Invalid or partial {key} record")
            owner = record.get("source_file")
            if not isinstance(owner, str) or owner not in allowed:
                raise ValueError(f"Record owner was not assigned to this chunk: {owner!r}")
            if key == "edges":
                endpoints = (record.get("source", record.get("from")), record.get("target", record.get("to")))
                if any(not isinstance(value, str) or not value for value in endpoints):
                    raise ValueError("Semantic edge must have string endpoints")
            elif not isinstance(record.get("id"), str) or not record["id"]:
                raise ValueError(f"Semantic {key} record must have a string ID")
            if key == "hyperedges":
                members = record.get("nodes")
                if not isinstance(members, list) or any(not isinstance(member, str) or not member for member in members):
                    raise ValueError("Semantic hyperedge must have a list of string nodes")
        grouped[key] = records
    return grouped


def _validated_result(result: dict, assigned: set[str], expected: dict) -> dict[str, list[dict]]:
    if (any(result.get(flag) for flag in ("error", "errors", "failed_chunks", "_partial", "partial", "incomplete_sources"))
            or result.get("finish_reason") not in (None, "stop")):
        raise ValueError("Failed, partial or truncated semantic result")
    completed = _source_list(result.get("completed_sources"), "completed_sources")
    if completed != assigned:
        raise ValueError(f"Incomplete source declarations. Missing: {sorted(assigned - completed)}. "
                         f"Unassigned: {sorted(completed - assigned)}")
    coverage = result.get("coverage", {})
    viewed = _source_list(result.get("viewed_images", []), "viewed_images")
    images = {source for source in assigned if expected[source]["unit"] == "image"}
    if viewed != images:
        raise ValueError(f"Missing or invalid visual read evidence: {sorted(viewed ^ images)}")
    if not isinstance(coverage, dict) or set(coverage) != assigned - images:
        raise ValueError(f"Coverage must report every assigned non-image source: {sorted(assigned - images)}")
    for source, observed in coverage.items():
        snapshot = expected[source]
        count = snapshot["count"]
        if type(observed) is not int or (observed <= 0 if count is None else observed != count):
            raise ValueError(f"Incomplete coverage for {source}: got {observed!r}, expected {count}")
    return _records(result, assigned)


def collect_inline_semantic(out: Path, spec: Path, *, allow_serial: bool = False) -> None:
    """Validate B3, cache fully evidenced results, and write Part C's input.

    Missing, stale, partial or invalid chunks raise without writing semantic
    cache entries or the merged artifact. A current direct submission takes
    precedence, including when every declared source has empty record lists.
    OpenCode may opt in to the fallback with an explicit numbered file manifest.
    """
    batch = _read_json(out / _BATCH)
    root = _source_root(out)
    prompt_bytes = spec.read_bytes()
    if batch["root"] != str(root) or batch["prompt"] != hashlib.sha256(prompt_bytes).hexdigest():
        raise ValueError("The semantic root or prompt changed since B0; retry from B0")
    prompt = prompt_bytes.decode("utf-8")
    uncached = batch["uncached"]
    chunks = _current_chunks(out, batch, allow_serial)
    remaining = set(uncached)
    new = {name: [] for name in _RECORDS}
    by_source = {name: {key: [] for key in _RECORDS} for name in uncached}
    tokens = {"input_tokens": 0, "output_tokens": 0}
    for chunk in chunks:
        if not isinstance(chunk, dict):
            raise ValueError("Each current chunk must be a JSON object")
        assigned = _source_list(chunk.get("files"), "assigned files")
        if not assigned or not assigned <= remaining:
            raise ValueError("Chunk names unexpected sources, repeats a source, or is empty")
        result = chunk.get("result")
        if not isinstance(result, dict):
            raise ValueError("Missing semantic result")
        records = _validated_result(result, assigned, uncached)
        remaining -= assigned
        for key, values in records.items():
            new[key].extend(values)
            for item in values:
                by_source[item["source_file"]][key].append(item)
        for key in tokens:
            count = result.get(key, 0)
            if type(count) is not int or count < 0:
                raise ValueError(f"{key} must be a nonnegative integer")
            tokens[key] += count
    if remaining:
        raise ValueError(f"Missing results for assigned sources: {sorted(remaining)}")
    for source, snapshot in (batch["hits"] | uncached).items():
        if _source_snapshot(Path(source), root) != snapshot:
            raise ValueError(f"Source changed since B0; retry from B0: {source}")

    cached = batch["cached"]
    merged = {key: cached[key] + new[key] for key in _RECORDS}
    # Stock B3 deduplicates node IDs in encounter order. Edge direction and
    # relationship records remain intact for the existing Part C/build path.
    seen = set()
    nodes = []
    for node in merged["nodes"]:
        if node["id"] not in seen:
            nodes.append(node)
            seen.add(node["id"])
    merged["nodes"] = nodes
    content = json.dumps({**merged, **tokens}, ensure_ascii=False)

    saved = 0
    for source, records in by_source.items():
        snapshot = uncached[source]
        if snapshot["unit"] == "host":
            continue
        save_cached(
            Path(source), {**records, "complete_source": True}, root=root,
            kind=batch["kind"], cache_root=out.parent, prompt=prompt,
            salt=snapshot["sha256"],
        )
        saved += 1
    _publish_text(out / _OUTPUT, content)
    print(f"Cached {saved} files")
    if saved != len(uncached):
        print(f"Retained {len(uncached) - saved} host-read sources for this build without caching")
    print(f"Extraction complete - {len(nodes)} nodes, {len(merged['edges'])} edges")
