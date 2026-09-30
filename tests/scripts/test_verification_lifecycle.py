"""Behavioral contracts for dependency-verification lifecycle decisions."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone

import pytest

from scripts.verification.lifecycle import (
    evidence_status,
    promotion_eligible,
    proposal_id,
    validate_diff,
    validate_ledger,
    proposal_decision,
    rejection_reason,
)


def qualifying_evidence():
    expected_head = "e" * 40
    return {
        "source_revision": "a" * 40,
        "oracle_revision": "a" * 40,
        "lock_digests": {"3.12": "lock-a", "3.14": "lock-b"},
        "scope": "full",
        "expected_head": expected_head,
        "candidate_head": expected_head,
        "required_execution_complete": True,
        "failed": False,
        "required_review": True,
    }


def test_main_advance_invalidates_old_green_evidence():
    evidence = qualifying_evidence()
    current = dict(evidence, verification_contains_release=True)
    assert promotion_eligible(evidence, current)[0]
    current["source_revision"] = "b" * 40
    assert not promotion_eligible(evidence, current)[0]


@pytest.mark.parametrize(
    ("field", "changed"),
    [
        ("lock_digests", {"3.12": "changed", "3.14": "lock-b"}),
        ("oracle_revision", "c" * 40),
        ("scope", ["backend-a"]),
        ("expected_head", "d" * 40),
    ],
)
def test_promotion_rejects_changed_qualifying_inputs(field, changed):
    evidence = qualifying_evidence()
    current = dict(evidence, verification_contains_release=True)
    current[field] = changed
    assert promotion_eligible(evidence, current)[0] is False


def test_optional_skip_and_unpaired_boundary_do_not_invalidate_completed_execution():
    evidence = qualifying_evidence()
    evidence.update(optional_skips=["optional test"], boundary_pairs=[])
    current = dict(evidence, verification_contains_release=True, optional_skips=["optional test"], boundary_pairs=[])
    assert promotion_eligible(evidence, current)[0]


def test_proposal_id_is_stable_across_presentation_metadata():
    selection = {
        "source_revision": "a" * 40,
        "oracle_revision": "b" * 40,
        "interpreters": ["3.12", "3.14"],
        "locks": [
            {"python": "3.12", "packages": [{"name": "demo", "version": "1.0", "artifact": "sha256:abc", "source": None}]}
        ],
        "formatted_at": "2026-09-30T00:00:00Z",
    }
    presentation_variant = dict(selection, formatted_at="later", summary="different formatting")
    assert proposal_id(selection) == proposal_id(presentation_variant)
    presentation_variant["source_revision"] = "c" * 40
    assert proposal_id(selection) != proposal_id(presentation_variant)


def test_rejected_closed_candidate_deduplicates_until_inputs_change_or_owner_reconsiders():
    candidate = {
        "source_revision": "a" * 40,
        "oracle_revision": "b" * 40,
        "interpreters": ["3.12", "3.14"],
        "locks": [{"python": "3.12", "packages": [{"name": "demo", "version": "1.0", "artifact": "sha256:abc", "source": None}]}],
    }
    pending_rejection = [{"state": "closed", "purpose": "candidate", "proposal_id": proposal_id(candidate),
                          "labels": ["rejected: owner declined"], "comments": []}]
    assert proposal_decision(candidate, [], pending_rejection)["action"] == "summary"
    changed = dict(candidate, source_revision="c" * 40)
    assert proposal_decision(changed, [], pending_rejection)["action"] == "propose"
    assert proposal_decision(candidate, [], pending_rejection, reconsider=True)["action"] == "propose"


def test_closed_rejection_without_reason_is_not_accepted():
    with pytest.raises(ValueError):
        rejection_reason([], ["closing this PR"])


def ledger_entry(**overrides):
    entry = {
        "decision": "rejected",
        "stack_hash": None,
        "lane": "candidate",
        "source_revision": "a" * 40,
        "oracle_revision": "a" * 40,
        "lock_digests": {"3.12": "x"},
        "proposal_id": "e" * 64,
        "result_id": "run-42-attempt-2",
        "run_id": "run-42",
        "run_attempt": 2,
        "artifact_url": "https://example.invalid/artifacts/run-42-attempt-2",
        "evidence_refs": ["https://example.invalid/artifacts/run-42-attempt-2"],
        "decided_by": "owner",
        "date": "2026-09-30",
        "reason": "rejected: changed behavior",
    }
    entry.update(overrides)
    return entry


def jsonl(*entries):
    return b"".join((json.dumps(item, sort_keys=True) + "\n").encode() for item in entries)


def test_ledger_accepts_append_and_preserves_null_stack_for_pre_environment_failure():
    base = jsonl(ledger_entry())
    proposed = base + jsonl(ledger_entry(decision="finding_dispositioned", stack_hash=None, result_id="setup-failure-attempt-1"))
    validate_ledger(base, proposed)


@pytest.mark.parametrize("proposed", [b"", b'{"decision":"changed"}\n'])
def test_ledger_rejects_mutation_or_removal_of_existing_bytes(proposed):
    base = jsonl(ledger_entry())
    with pytest.raises(ValueError):
        validate_ledger(base, proposed)


def test_ledger_rejects_embedded_computed_status_and_missing_evidence_identity():
    base = b""
    with pytest.raises(ValueError):
        validate_ledger(base, jsonl(ledger_entry(evidence_status="available")))
    with pytest.raises(ValueError):
        validate_ledger(base, jsonl(ledger_entry(result_id=None)))


def test_evidence_status_uses_utc_ninety_day_retention_and_artifact_existence():
    entry = ledger_entry(date="2026-06-01")
    assert evidence_status(entry, datetime(2026, 8, 29, tzinfo=timezone.utc), True) == "available"
    assert evidence_status(entry, datetime(2026, 8, 30, tzinfo=timezone.utc), True) == "raw_evidence_unavailable"
    assert evidence_status(dict(entry, date="2026-09-01"), datetime(2026, 9, 30, tzinfo=timezone.utc), False) == "raw_evidence_unavailable"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def init_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "verification")
    git(repo, "config", "user.email", "bot@example.invalid")
    git(repo, "config", "user.name", "Verification Bot")
    (repo / "pylock.verify.toml").write_text("packages = []\n")
    (repo / "pylock.verify-candidate-3.12.toml").write_text("packages = []\n")
    (repo / "pylock.verify-candidate-3.14.toml").write_text("packages = []\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "base")
    base = git(repo, "rev-parse", "HEAD")
    (repo / "pylock.verify.toml").write_text("packages = []\n# candidate reference\n")
    (repo / "pylock.verify-candidate-3.12.toml").write_text("packages = []\n# candidate 3.12\n")
    (repo / "pylock.verify-candidate-3.14.toml").write_text("packages = []\n# candidate 3.14\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "candidate")
    return repo, base, git(repo, "rev-parse", "HEAD")


def test_candidate_diff_allows_only_lock_selection_and_provisional_ledger(tmp_path, monkeypatch):
    repo, base, head = init_repo(tmp_path)
    monkeypatch.chdir(repo)
    validate_diff("candidate", base, head, base)
    (repo / "src" ).mkdir()
    (repo / "src" / "unexpected.py").write_text("not permitted\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "unexpected")
    with pytest.raises(ValueError):
        validate_diff("candidate", base, git(repo, "rev-parse", "HEAD"), base)


def test_sync_diff_must_include_exact_source_revision(tmp_path):
    repo, base, head = init_repo(tmp_path)
    with pytest.raises(ValueError):
        validate_diff("sync", base, head, "f" * 40)
