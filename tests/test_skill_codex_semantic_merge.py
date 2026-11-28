"""Execute the generated inline semantic blocks against isolated workspaces."""
from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from tools.skillgen import gen


def _write_json(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


class InlineRun:
    def __init__(self, workspace: Path, host: str):
        self.workspace = workspace
        self.out = workspace / "graphify-out"
        self.out.mkdir()
        self.docs = [workspace / "one.md", workspace / "two.md"]
        self.docs[0].write_text("first\nsecond\n", encoding="utf-8")
        self.docs[1].write_text("", encoding="utf-8")
        artifacts = gen.render_all(gen.load_platforms(), only=host)
        self.skill = next(a.content for a in artifacts if a.path == f"graphify/skill-{host}.md")
        self.spec = workspace / "extraction spec.md"
        self.spec.write_text(next(a.content for a in artifacts if a.path.endswith("extraction-spec.md")),
                             encoding="utf-8")
        (self.out / ".graphify_root").write_text(str(workspace), encoding="utf-8")
        (self.out / ".graphify_python").write_text(sys.executable, encoding="utf-8")
        _write_json(self.out / ".graphify_detect.json", {"files": {"document": list(map(str, self.docs))}})
        _write_json(self.out / ".graphify_ast.json", {"nodes": [{"id": "ast_node"}], "edges": []})

    def block(self, marker, *, check=True, extra=""):
        matches = [block for block in re.findall(r"```bash\n(.*?)\n```", self.skill, re.S)
                   if marker in block]
        assert len(matches) == 1
        shell = matches[0].replace('"SPEC_PATH"', shlex.quote(str(self.spec)))
        return subprocess.run(["/bin/bash", "-c", shell + extra], cwd=self.workspace,
                              check=check, capture_output=True, text=True)

    def b0(self, *, deep=False):
        return self.block("prepare_inline_semantic(", extra=" --deep" if deep else "")

    def b3(self, *, check=True):
        return self.block("collect_inline_semantic(", check=check)

    def read(self, name):
        return json.loads((self.out / name).read_text(encoding="utf-8"))

    def envelope(self):
        files = list(map(str, self.docs))
        response = {"nodes": [{"id": "semantic_one", "label": "One", "source_file": files[0]}],
                    "edges": [{"source": "semantic_one", "target": "ast_node",
                               "relation": "references", "source_file": files[0]}],
                    "hyperedges": [], "completed_sources": files.copy(),
                    "coverage": dict(zip(files, (2, 0))), "viewed_images": [],
                    "input_tokens": 11, "output_tokens": 5}
        return {"batch_id": self.read(".graphify_inline_batch.json")["batch_id"],
                "chunks": [{"files": files, "result": response}]}

    def stage_direct(self, envelope):
        _write_json(self.out / ".graphify_inline_results.json", envelope)

    def stage_serial(self, envelope):
        names = []
        for index, chunk in enumerate(envelope["chunks"], 1):
            names.append(f".graphify_chunk_{index:02}.json")
            _write_json(self.out / names[-1], {"batch_id": envelope["batch_id"], **chunk})
        _write_json(self.out / ".graphify_completed_chunks.json",
                    {"batch_id": envelope["batch_id"], "chunks": names})

    def cache_entries(self):
        return list((self.out / "cache").glob("semantic*/*/*.json"))


@pytest.mark.parametrize(("host", "route"), [("codex", "direct"), ("opencode", "direct"),
                                             ("opencode", "serial")])
def test_successful_inline_collection_replays_explicit_empty_sources(tmp_path, host, route):
    run = InlineRun(tmp_path, host)
    assert "0 files hit, 2 files need extraction" in run.b0().stdout
    envelope = run.envelope()
    result = envelope["chunks"][0]["result"]
    getattr(run, f"stage_{route}")(envelope)
    if route == "direct":
        # The direct path must not fall through to a numbered manifest.
        (run.out / ".graphify_completed_chunks.json").write_text("broken", encoding="utf-8")
    assert "Cached 2 files" in run.b3().stdout
    merged = run.read(".graphify_semantic.json")
    assert merged["nodes"] == result["nodes"]
    assert merged["edges"] == result["edges"]
    assert (merged["input_tokens"], merged["output_tokens"]) == (11, 5)
    entries = [json.loads(path.read_bytes()) for path in run.cache_entries()]
    assert len(entries) == 2
    assert all(entry["complete_source"] is True for entry in entries)
    assert sum(not any(entry[key] for key in ("nodes", "edges", "hyperedges"))
               for entry in entries) == 1

    run.block("# Merge: AST nodes first")
    complete = run.read(".graphify_extract.json")
    assert [node["id"] for node in complete["nodes"]] == ["ast_node", "semantic_one"]
    assert complete["edges"] == [{**merged["edges"][0], "_origin": "semantic"}]

    assert "2 files hit, 0 files need extraction" in run.b0().stdout
    assert not (run.out / ".graphify_inline_results.json").exists()
    assert not list(run.out.glob(".graphify_chunk_*.json"))
    assert "Cached 0 files" in run.b3().stdout
    warm = run.read(".graphify_semantic.json")
    assert warm["nodes"] == merged["nodes"]
    assert warm["edges"] == merged["edges"]
    assert (warm["input_tokens"], warm["output_tokens"]) == (0, 0)
    assert "0 files hit, 2 files need extraction" in run.b0(deep=True).stdout


@pytest.mark.parametrize("problem", ["missing", "malformed", "truncated", "partial", "short",
                                    "no_coverage", "omitted_empty", "foreign_owner",
                                    "stale", "duplicate_key", "source_changed", "prompt_changed"])
def test_codex_b3_refuses_missing_or_unproven_results_before_cache(tmp_path, problem):
    run = InlineRun(tmp_path, "codex")
    run.b0()
    envelope = run.envelope()
    result = envelope["chunks"][0]["result"]
    if problem == "truncated":
        result["finish_reason"] = "length"
    elif problem == "partial":
        result["_partial"] = True
    elif problem == "short":
        result["coverage"][str(run.docs[0])] = 1
    elif problem == "no_coverage":
        result.pop("coverage")
    elif problem == "omitted_empty":
        result["completed_sources"].pop()
    elif problem == "foreign_owner":
        result["nodes"][0]["source_file"] = str(tmp_path / "foreign.md")
    elif problem == "stale":
        envelope["batch_id"] = "stale"
    elif problem == "source_changed":
        run.docs[0].write_text("other\nsecond\n", encoding="utf-8")
    elif problem == "prompt_changed":
        run.spec.write_text("Different prompt", encoding="utf-8")
    if problem == "malformed":
        (run.out / ".graphify_inline_results.json").write_text("{", encoding="utf-8")
    elif problem == "duplicate_key":
        path = run.out / ".graphify_inline_results.json"
        path.write_text('{"batch_id":"shadowed",' + json.dumps(envelope)[1:], encoding="utf-8")
    elif problem != "missing":
        run.stage_direct(envelope)

    assert run.b3(check=False).returncode != 0
    assert run.cache_entries() == []
    assert not (run.out / ".graphify_semantic.json").exists()
    assert not (run.out / "graph.json").exists()
    assert "0 files hit, 2 files need extraction" in run.b0().stdout
    run.stage_direct(run.envelope())
    assert "Cached 2 files" in run.b3().stdout


def test_serial_requires_the_opencode_manifest_and_does_not_mask_an_invalid_direct_result(tmp_path):
    codex = InlineRun(tmp_path, "codex")
    codex.b0()
    codex.stage_serial(codex.envelope())
    assert "Missing current inline results" in codex.b3(check=False).stderr

    workspace = tmp_path / "opencode"
    workspace.mkdir()
    opencode = InlineRun(workspace, "opencode")
    opencode.b0()
    opencode.stage_serial(opencode.envelope())
    _write_json(opencode.out / ".graphify_inline_results.json", {"batch_id": "stale", "chunks": []})
    assert "current B0 batch ID" in opencode.b3(check=False).stderr
    assert opencode.cache_entries() == []
