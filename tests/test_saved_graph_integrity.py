from __future__ import annotations

import json
import shutil
from pathlib import Path

import networkx as nx
import pytest
from networkx.readwrite import json_graph

from graphify.__main__ import main
from graphify.export import to_json
from graphify.paths import read_graph_json
from graphify.saved_graph import GraphIntegrityError


def _sample():
    graph = nx.DiGraph()
    graph.add_node("caller", label="appCaller", source_file="app.py", source_location="L7")
    graph.add_node("callee", label="computeValue", source_file="maths.py", source_location="L9")
    graph.add_edge("caller", "callee", relation="calls", confidence="EXTRACTED")
    return graph


def _publish(root, graph=None):
    path = root / "graphify-out" / "graph.json"
    assert to_json(graph if graph is not None else _sample(), {0: ["caller", "callee"]}, str(path))
    return path


def _cli(monkeypatch, *args):
    # Keep fresh skill installation and query logs out of these CLI tests.
    monkeypatch.setattr("graphify.__main__._check_skill_version", lambda *_: None)
    monkeypatch.setattr("graphify.__main__._pin_hash_seed_if_needed", lambda: None)
    monkeypatch.setenv("GRAPHIFY_QUERY_LOG_DISABLE", "1")
    monkeypatch.setattr("sys.argv", ["graphify", *map(str, args)])
    main()


@pytest.mark.parametrize(
    ("args", "citation"),
    [
        (("explain", "computeValue"), "maths.py L9"),
        (("affected", "computeValue"), "app.py:L7"),
        (("path", "appCaller", "computeValue"), "appCaller --calls [EXTRACTED]--> computeValue"),
        (("query", "computeValue"), "src=maths.py loc=L9"),
    ],
)
def test_native_citation_refuses_tampered_graph(tmp_path, monkeypatch, capsys, args, citation):
    path = _publish(tmp_path)
    _cli(monkeypatch, *args, "--graph", path)
    assert citation in capsys.readouterr().out
    tampered = path.read_bytes().replace(b"maths.py", b"wrong.py").replace(b"app.py", b"bad.py")
    path.write_bytes(tampered)
    receipt = path.with_name(".graphify_integrity.json")
    original_receipt = receipt.read_bytes()
    for _ in range(2):
        with pytest.raises(SystemExit) as refused:
            _cli(monkeypatch, *args, "--graph", path)
        assert refused.value.code == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "saved graph integrity" in captured.err
    assert receipt.read_bytes() == original_receipt
    assert path.read_bytes() == tampered


@pytest.mark.parametrize("moved", [False, True])
def test_relocated_output_rejected(tmp_path, moved):
    source = _publish(tmp_path)
    destination = tmp_path / "different" / "graphify-out"
    destination.parent.mkdir()
    if moved:
        source.parent.rename(destination)
    else:
        shutil.copytree(source.parent, destination)
    with pytest.raises(GraphIntegrityError, match="receipt does not match"):
        read_graph_json(destination / source.name)


def test_missing_receipt_does_not_revert_to_legacy(tmp_path):
    path = _publish(tmp_path)
    receipt = path.with_name(".graphify_integrity.json")
    receipt.unlink()
    for reader in (read_graph_json, lambda path: to_json(_sample(), {}, str(path), force=True)):
        with pytest.raises(GraphIntegrityError, match="receipt is missing"):
            reader(path)
    assert not receipt.exists()


def test_legacy_and_aliases(tmp_path, monkeypatch, capsys):
    path = _publish(tmp_path)
    alias = tmp_path / "alias.json"
    alias.symlink_to(path)
    _cli(monkeypatch, "explain", "computeValue", "--graph", alias)
    assert "maths.py L9" in capsys.readouterr().out
    legacy = tmp_path / "legacy.json"
    legacy.write_text(json.dumps(json_graph.node_link_data(_sample(), edges="links")), encoding="utf-8")
    assert read_graph_json(legacy)["nodes"][0]["source_file"] == "app.py"
    path.unlink()
    path.symlink_to(legacy)
    with pytest.raises(SystemExit) as refused:
        _cli(monkeypatch, "explain", "computeValue", "--graph", path)
    assert refused.value.code == 1
    assert "replaced by a symlink" in capsys.readouterr().err


@pytest.mark.parametrize("no_cluster", [False, True])
def test_update_republishes_legitimate_changes_then_refuses_corruption(tmp_path, monkeypatch, capsys, no_cluster):
    source = tmp_path / "maths.py"
    source.write_text("def calc_total():\n    return 1\n", encoding="utf-8")
    args = ("update", str(tmp_path), *(("--no-cluster",) if no_cluster else ()))
    _cli(monkeypatch, *args)
    path = tmp_path / "graphify-out" / "graph.json"
    receipt = path.with_name(".graphify_integrity.json")
    before = receipt.read_bytes()
    assert any("calc_total" in n.get("label", "") for n in read_graph_json(path)["nodes"])
    source.write_text("\n\ndef calc_total():\n    return 1\n", encoding="utf-8")
    _cli(monkeypatch, *args)
    after = receipt.read_bytes()
    assert before != after
    assert any(n.get("source_location") == "L3" for n in read_graph_json(path)["nodes"])
    wrong = path.read_bytes().replace(b'"L3"', b'"L8"')
    path.write_bytes(wrong)
    capsys.readouterr()
    with pytest.raises(SystemExit) as refused:
        _cli(monkeypatch, *args)
    assert refused.value.code == 1
    assert "saved graph integrity" in capsys.readouterr().err
    assert path.read_bytes() == wrong
    assert receipt.read_bytes() == after


def test_reader_consumes_exact_verified_payload(tmp_path, monkeypatch):
    import hashlib

    path = _publish(tmp_path)
    original = path.read_bytes()
    tampered = original.replace(b"maths.py", b"wrong.py")
    sha256 = hashlib.sha256

    def change_path_after_read(payload):
        path.write_bytes(tampered)
        return sha256(payload)

    with monkeypatch.context() as during_read:
        during_read.setattr(hashlib, "sha256", change_path_after_read)
        data = read_graph_json(path)
    assert any(n.get("source_file") == "maths.py" for n in data["nodes"])
    with pytest.raises(GraphIntegrityError, match="receipt does not match"):
        read_graph_json(path)


def test_interrupted_receipt_publication_fails_closed(tmp_path, monkeypatch):
    from graphify import paths

    path = _publish(tmp_path)
    initial_receipt = path.with_name(".graphify_integrity.json").read_bytes()
    graph = _sample()
    graph.nodes["callee"]["source_location"] = "L12"

    def fail_receipt(*args, **kwargs):
        raise OSError("simulated interruption before receipt replacement")

    with monkeypatch.context() as during_publish:
        during_publish.setattr(paths, "write_json_atomic", fail_receipt)
        with pytest.raises(OSError, match="simulated interruption"):
            _publish(tmp_path, graph)
    assert path.with_name(".graphify_integrity.json").read_bytes() == initial_receipt
    with pytest.raises(GraphIntegrityError, match="receipt does not match"):
        read_graph_json(path)
    with pytest.raises(GraphIntegrityError, match="receipt does not match"):
        _publish(tmp_path)


def test_canonical_to_json_republishes_semantic_citation(tmp_path):
    graph = _sample()
    graph.add_node(
        "semantic", label="Related requirement", source_file="design.md",
        file_type="rationale", source_location="L12",
    )
    graph.add_edge("caller", "semantic", relation="semantically_similar", confidence="INFERRED")
    path = _publish(tmp_path, graph)
    receipt = path.with_name(".graphify_integrity.json")
    before = receipt.read_bytes()
    graph.nodes["semantic"]["source_location"] = "L22"
    _publish(tmp_path, graph)
    assert receipt.read_bytes() != before
    data = read_graph_json(path)
    assert next(n for n in data["nodes"] if n["id"] == "semantic")["source_location"] == "L22"


def test_interrupted_clustered_update_recovers_report(tmp_path, monkeypatch):
    """A retry must rebuild a report interrupted after a valid graph receipt."""
    from graphify import paths

    source = tmp_path / "sample.py"
    source.write_text("def first(): pass\n", encoding="utf-8")
    args = ("update", str(tmp_path))
    _cli(monkeypatch, *args)
    output = tmp_path / "graphify-out"
    report = output / "GRAPH_REPORT.md"
    previous = report.read_text(encoding="utf-8")
    source.write_text("def first(): pass\ndef second(): return first()\n", encoding="utf-8")

    class Interrupted(BaseException):
        pass

    replace = paths._atomic_replace

    def stop_after_receipt(path, writer):
        replace(path, writer)
        if Path(path) == output / ".graphify_integrity.json":
            raise Interrupted

    with monkeypatch.context() as stopped:
        stopped.setattr(paths, "_atomic_replace", stop_after_receipt)
        with pytest.raises(Interrupted):
            _cli(stopped, *args)
    graph = read_graph_json(output / "graph.json")
    assert any(n["label"] == "second()" for n in graph["nodes"])
    assert report.read_text(encoding="utf-8") != previous
    _cli(monkeypatch, *args)
    summary = f"{len(graph['nodes'])} nodes · {len(graph['links'])} edges"
    assert summary in report.read_text(encoding="utf-8")
