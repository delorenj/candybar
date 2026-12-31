import json
import subprocess
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from candybar.steward import reports


@contextmanager
def response(data):
    yield SimpleNamespace(read=lambda: data)


@pytest.mark.parametrize("state", ["published", "duplicate", "superseded"])
def test_terminal_receipts_and_exact_bytes(tmp_path, monkeypatch, state):
    url = "https://example.org/evaluation.md"
    calls = []
    def invoke(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({"ok": True, "state": state, "entry_url": url}, indent=2) + "\n" + url + "\n")
    monkeypatch.setattr(reports.subprocess, "run", invoke)
    monkeypatch.setattr(reports.urllib.request, "urlopen", lambda *a, **k: response(b"report\n"))
    report = reports.write_and_upload(name="job", evaluation={"reportKey": "2026-12-31/test.md"}, markdown="report\n", payload={"evaluation": {}}, project="origin", reports_dir=tmp_path)
    assert report.url == url and report.json.exists()
    assert calls[0][0][-4:] == ["--project", "origin", "--date", "2026-12-31"]
    assert str(report.json) not in calls[0][0]


@pytest.mark.parametrize("state", ["pending", "failed", "rejected", "unknown"])
def test_nonterminal_or_failed_never_succeeds(tmp_path, monkeypatch, state):
    url = "https://example.org/pending.md"
    monkeypatch.setattr(reports.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({"ok": True, "state": state, "entry_url": url}) + "\n" + url))
    with pytest.raises(reports.ReportError):
        reports.write_and_upload(name="job", evaluation={"reportKey": "2026-12-31/test.md"}, markdown="report", payload={}, project="origin", reports_dir=tmp_path)


def test_timeout_surfaces_failure(tmp_path, monkeypatch):
    def timeout(*a, **k):
        raise subprocess.TimeoutExpired("publisher", 60)
    monkeypatch.setattr(reports.subprocess, "run", timeout)
    with pytest.raises(reports.ReportError, match="publisher failed"):
        reports.write_and_upload(name="job", evaluation={"reportKey": "2026-12-31/test.md"}, markdown="report", payload={}, project="origin", reports_dir=tmp_path)


def test_superseded_different_bytes_fails(tmp_path, monkeypatch):
    url = "https://example.org/report.md"
    monkeypatch.setattr(reports.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({"ok": True, "state": "superseded", "entry_url": url}) + "\n" + url))
    monkeypatch.setattr(reports.urllib.request, "urlopen", lambda *a, **k: response(b"other"))
    with pytest.raises(reports.ReportError, match="differs"):
        reports.write_and_upload(name="job", evaluation={"reportKey": "2026-12-31/test.md"}, markdown="report", payload={}, project="origin", reports_dir=tmp_path)
