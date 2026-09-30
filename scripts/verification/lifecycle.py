"""Trusted proposal, decision-ledger, and verification-branch lifecycle tools.

All GitHub-facing inputs are treated as untrusted data. Mutation commands are
local Git operations; callers must separately authorize and submit any remote
updates with a narrowly scoped installation token.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

LEDGER_PATH = "verification/ledger.jsonl"
INITIAL_LOCKS = ("pylock.verify.toml", "pylock.verify-minimum.toml")
CANDIDATE_LOCK = re.compile(r"pylock\.verify-candidate-[A-Za-z0-9._-]+\.toml\Z")
LOCK_PATHS = set(INITIAL_LOCKS)
MAX_LEDGER_ATTEMPTS = 3
REJECTION_REASON = re.compile(r"(?im)^\s*rejected:\s*(\S.*)$")
REQUIRED_LEDGER_FIELDS = {
    "decision", "stack_hash", "lane", "source_revision", "oracle_revision",
    "lock_digests", "result_id", "proposal_id", "run_id", "run_attempt",
    "artifact_url", "evidence_refs", "decided_by", "date", "reason",
}
DECISIONS = {"promoted", "rejected", "boundary_moved", "finding_dispositioned"}


class LifecycleError(ValueError):
    """An invalid or stale lifecycle operation."""


def _canonical(value: Any) -> Any:
    """Normalize JSON-compatible package/artifact selections."""
    if isinstance(value, dict):
        omitted = {"formatted_at", "generated_at", "timestamp", "summary", "workflow_run", "run_id", "run_attempt", "created_at", "updated_at", "downloaded_at", "toml_format"}
        return {key: _canonical(item) for key, item in sorted(value.items()) if key not in omitted}
    if isinstance(value, list):
        items = [_canonical(item) for item in value]
        return sorted(items, key=lambda item: json.dumps(item, sort_keys=True, separators=(",", ":"), ensure_ascii=False))
    return value


def _lock_selections(inputs: dict) -> Any:
    for key in ("lock_selections", "locks", "lock_inputs", "selections"):
        if key in inputs:
            return inputs[key]
    return None


def proposal_id(inputs: dict) -> str:
    """Hash stable source/oracle/interpreter and complete lock selections."""
    if not isinstance(inputs, dict):
        raise TypeError("proposal inputs must be an object")
    lock_selections = _lock_selections(inputs)
    if lock_selections is None:
        raise LifecycleError("proposal inputs must include all candidate lock selections")
    source = inputs.get("source_revision")
    oracle = inputs.get("oracle_revision")
    interpreters = inputs.get("interpreters", inputs.get("python_versions"))
    if not source or not oracle or not isinstance(interpreters, (list, tuple)) or not interpreters:
        raise LifecycleError("proposal inputs require source_revision, oracle_revision, and interpreter set")
    identity = {
        "source_revision": source,
        "oracle_revision": oracle,
        "interpreters": sorted(set(interpreters)),
        "locks": _canonical(lock_selections),
    }
    return hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def _git(repo: str | Path, *args: str, check: bool = True) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], text=True, capture_output=True)
    if check and result.returncode:
        raise LifecycleError(result.stderr.strip() or f"git {' '.join(args)} failed")
    return result.stdout.strip()


def _commit_exists(repo: str | Path, ref: str) -> bool:
    if not ref:
        return False
    return subprocess.run(
        ["git", "-C", str(repo), "cat-file", "-e", f"{ref}^{{commit}}"],
        capture_output=True,
    ).returncode == 0


def _is_ancestor(repo: str | Path, ancestor: str, descendant: str) -> bool:
    return subprocess.run(
        ["git", "-C", str(repo), "merge-base", "--is-ancestor", ancestor, descendant],
        capture_output=True,
    ).returncode == 0



def _github_request(repository: str, path: str, *, method: str = "GET", payload: dict | None = None) -> Any:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise LifecycleError("remote repository must be an explicit owner/name slug")
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        raise LifecycleError("GitHub API operation requires a scoped GH_TOKEN or GITHUB_TOKEN")
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    url = f"{api}/repos/{repository}/{path.lstrip('/')}"
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(
        url, data=data, method=method,
        headers={"Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}",
                 "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read()
    except urllib.error.HTTPError as exc:
        # Do not surface request headers, bearer token, or external response
        # bodies that could echo sensitive information.
        raise LifecycleError(f"GitHub API {method} {path} returned HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise LifecycleError(f"GitHub API unavailable for {method} {path}: {exc.reason}") from exc
    if not body:
        return {}
    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise LifecycleError(f"GitHub API {method} {path} returned invalid JSON") from exc

def _github_paginated(repository: str, path: str) -> list[dict]:
    separator = "&" if "?" in path else "?"
    results = []
    page = 1
    while True:
        batch = _github_request(repository, f"{path}{separator}per_page=100&page={page}")
        if not isinstance(batch, list):
            raise LifecycleError(f"GitHub API {path} did not return a list")
        results.extend(batch)
        if len(batch) < 100:
            return results
        page += 1


def _remote_pr(repository: str, number: int, *, purpose: str, base_branch: str, actors: set[str]) -> dict:
    pr = _github_request(repository, f"pulls/{number}")
    actual_repo = pr.get("base", {}).get("repo", {}).get("full_name")
    head_repo = pr.get("head", {}).get("repo", {}).get("full_name")
    labels = {label.get("name") for label in pr.get("labels", [])}
    if actual_repo != repository or head_repo != repository:
        raise LifecycleError("PR base/head repository identity is not the authorized repository")
    if pr.get("base", {}).get("ref") != base_branch:
        raise LifecycleError("PR targets an unexpected base branch")
    if pr.get("user", {}).get("login") not in actors:
        raise LifecycleError("PR actor is not the configured verification bot")
    expected_label = {"candidate": "verification-candidate", "ledger": "verification-ledger", "sync": "verification-sync"}[purpose]
    if expected_label not in labels:
        raise LifecycleError("PR purpose label does not match the requested lifecycle operation")
    return pr


def _remote_closed_candidates(repository: str, base_branch: str, actors: set[str], reviewers: set[str]) -> list[dict]:
    pulls = _github_paginated(repository, f"pulls?state=closed&base={urllib.parse.quote(base_branch)}")
    summaries = []
    for pr in pulls:
        labels = {label.get("name") for label in pr.get("labels", [])}
        if pr.get("merged_at") or "verification-candidate" not in labels:
            continue
        if pr.get("base", {}).get("repo", {}).get("full_name") != repository or pr.get("head", {}).get("repo", {}).get("full_name") != repository:
            continue
        if pr.get("base", {}).get("ref") != base_branch or pr.get("user", {}).get("login") not in actors:
            continue
        comments = _github_paginated(repository, f"issues/{pr['number']}/comments")
        comments = [comment for comment in comments if comment.get("user", {}).get("login") in reviewers]
        timeline = _github_paginated(repository, f"issues/{pr['number']}/timeline")
        trusted_labels = [
            label for label in labels if label and label.lower().startswith("rejected:")
            and any(event.get("event") == "labeled" and event.get("label", {}).get("name") == label
                    and event.get("actor", {}).get("login") in reviewers for event in timeline)
        ]
        try:
            reason = rejection_reason(trusted_labels, comments)
        except LifecycleError:
            continue
        body = pr.get("body") or ""
        match = re.search(r"(?im)^proposal_id:\s*([0-9a-f]{64})\s*$", body)
        inputs_match = re.search(r"(?im)^verification_inputs_json:\s*(\{.*\})\s*$", body)
        if match and inputs_match:
            captured = json.loads(inputs_match.group(1))
            if proposal_id(captured) != match.group(1):
                raise LifecycleError("closed candidate PR captured inputs do not match its proposal ID")
            summaries.append({"state": "closed", "purpose": "candidate", "proposal_id": match.group(1),
                              "merged": False, "labels": [f"rejected: {reason}"], "comments": comments})


def _remote_ref(repository: str, branch: str) -> str:
    encoded = urllib.parse.quote(branch, safe="/")
    try:
        ref = _github_request(repository, f"git/ref/heads/{encoded}")
    except LifecycleError as exc:
        if "HTTP 404" in str(exc):
            return ""
        raise
    return ref.get("object", {}).get("sha", "")


def _push_head(repo: Path, git_remote: str, branch: str, expected_remote_head: str | None) -> None:
    lease = f"refs/heads/{branch}:{expected_remote_head or ''}"
    result = subprocess.run(
        ["git", "-C", str(repo), "push", f"--force-with-lease={lease}", git_remote, f"HEAD:refs/heads/{branch}"],
        text=True, capture_output=True,
    )
    if result.returncode:
        raise LifecycleError("remote branch changed or push was refused; refresh from its expected head before retry")


def validate_diff(purpose: str, base: str, head: str, source_revision: str, *, repository: str | Path | None = None) -> None:
    """Validate a purpose-specific tree delta; refs are immutable commits."""
    repo = Path(repository or Path.cwd())
    base_sha = _git(repo, "rev-parse", f"{base}^{{commit}}")
    head_sha = _git(repo, "rev-parse", f"{head}^{{commit}}")
    source_sha = _git(repo, "rev-parse", f"{source_revision}^{{commit}}")
    if purpose not in {"candidate", "ledger", "sync"}:
        raise LifecycleError(f"unknown PR purpose {purpose!r}")
    changes = _diff_paths(repo, base_sha, head_sha)
    paths = [path for _, path in changes]
    if len(paths) != len(set(paths)):
        raise LifecycleError("renames and copies are not permitted in verification PRs")
    if purpose == "ledger":
        if paths != [LEDGER_PATH] or any(status[:1] not in {"M", "A"} for status, _ in changes):
            raise LifecycleError("ledger PR may append only verification/ledger.jsonl")
        before, after = _ledger_at(repo, base_sha), _ledger_at(repo, head_sha)
        if before is None or after is None or not _ledger_append(before, after):
            raise LifecycleError("ledger PR must preserve ledger bytes and append valid entries")
        return
    if purpose == "candidate":
        changed_locks: set[str] = set()
        for status, path in changes:
            if path == LEDGER_PATH:
                before, after = _ledger_at(repo, base_sha), _ledger_at(repo, head_sha)
                if before is None or after is None or not _ledger_append(before, after):
                    raise LifecycleError("candidate ledger change must append a valid provisional decision")
                entries = [json.loads(line) for line in after[len(before):].splitlines() if line]
                if not entries or any(entry.get("decision") != "promoted" or entry.get("lane") != "candidate" for entry in entries):
                    raise LifecycleError("candidate ledger may append only its provisional promoted entry")
            elif _is_lock(path) and (path in LOCK_PATHS or CANDIDATE_LOCK.fullmatch(path)) and status[:1] in {"A", "M"}:
                changed_locks.add(path)
            else:
                raise LifecycleError(f"candidate PR contains an unapproved path: {path}")
        _validate_candidate_locks(repo, head_sha, changed_locks)
        return
    if not _is_ancestor(repo, source_sha, head_sha):
        raise LifecycleError("sync head does not contain the exact released source revision")
    merged_tree = _sync_merge_tree(repo, base_sha, source_sha)
    head_tree = _git(repo, "rev-parse", f"{head_sha}^{{tree}}")
    changed_from_expected = _git(repo, "diff", "--name-only", merged_tree, head_tree).splitlines()
    lock_adjustments = {path for path in changed_from_expected if path in INITIAL_LOCKS}
    bootstrap_ledger = False
    if LEDGER_PATH in changed_from_expected:
        before, after = _ledger_at(repo, base_sha), _ledger_at(repo, head_sha)
        initial_absent = before is None and not any(_path_at(repo, base_sha, path) for path in INITIAL_LOCKS)
        bootstrap_ledger = initial_absent and after == b""
        if not bootstrap_ledger:
            raise LifecycleError("sync may create only an empty ledger before initial verification locks exist")
    extra = set(changed_from_expected) - set(INITIAL_LOCKS) - ({LEDGER_PATH} if bootstrap_ledger else set())
    if extra:
        raise LifecycleError(f"sync tree differs from exact released merge outside lock adjustments: {', '.join(sorted(extra))}")
    if not lock_adjustments and not changed_from_expected:
        raise LifecycleError("sync has no released changes or lock adjustments")

def _remote_candidate_upsert(args: argparse.Namespace, result: dict) -> dict:
    if not args.remote_repository:
        return result
    remote = args.remote_repository
    branch = args.candidate_branch or "bot/dependency-candidate"
    actors = set(args.allowed_actor or [])
    if not actors:
        raise LifecycleError("remote candidate mutation requires an approved bot actor allowlist")
    pr = _remote_pr(remote, args.pr_number, purpose="candidate", base_branch=args.base_branch, actors=actors) if args.pr_number else None
    remote_head = pr.get("head", {}).get("sha") if pr else _remote_ref(remote, branch)
    if args.expected_candidate_head and remote_head != args.expected_candidate_head:
        raise LifecycleError("candidate PR head changed; refusing remote update")
    if not args.expected_candidate_head and remote_head:
        raise LifecycleError("candidate branch already exists; supply PR number and exact expected head")
    if pr and pr.get("head", {}).get("ref") != branch:
        raise LifecycleError("candidate PR head ref is not the configured bot branch")
    head = _git(args.repository, "rev-parse", "HEAD")
    captured = result.get("proposal_inputs")
    if not isinstance(captured, dict) or proposal_id(captured) != result.get("proposal_id"):
        raise LifecycleError("candidate proposal inputs do not match the captured canonical proposal ID")
    if re.search(r"(?i)(https?://[^/@\s:]+:[^/@\s]+@|\"(?:token|secret|password|private_key)\"\s*:)", json.dumps(captured)):
        raise LifecycleError("candidate proposal inputs contain credentials")
    body = f"proposal_id: {result['proposal_id']}\nverification_inputs_json: {json.dumps(captured, sort_keys=True, separators=(',', ':'))}\n"
    _push_head(Path(args.repository).resolve(), args.git_remote, branch, remote_head or None)
    if pr:
        updated = _github_request(remote, f"pulls/{args.pr_number}", method="PATCH", payload={"body": body})
    else:
        updated = _github_request(remote, "pulls", method="POST", payload={
            "title": "Dependency verification candidate", "head": branch, "base": args.base_branch,
            "body": body, "draft": True,
        })
        labels = ["verification-candidate"]
        _github_request(remote, f"issues/{updated['number']}/labels", method="POST", payload={"labels": labels})
    if updated.get("head", {}).get("sha") not in {None, head}:
        raise LifecycleError("GitHub PR did not resolve to the exact pushed candidate head")
    result["pull_request"] = {"number": updated["number"], "head_sha": head, "draft": True, "url": updated.get("html_url")}
    return result


def _remote_finalize_candidate(args: argparse.Namespace, result: dict) -> dict:
    if not args.remote_repository or not args.pr_number:
        return result
    remote = args.remote_repository
    pr = _remote_pr(remote, args.pr_number, purpose="candidate", base_branch=args.base_branch, actors=set(args.allowed_actor or []))
    old_remote_head = pr.get("head", {}).get("sha")
    if old_remote_head != args.expected_candidate_head:
        raise LifecycleError("candidate PR head moved before finalization")
    _push_head(Path(args.repository).resolve(), args.git_remote, args.candidate_branch or "bot/dependency-candidate", old_remote_head)
    final_head = _git(args.repository, "rev-parse", "HEAD")
    _github_request(remote, "check-runs", method="POST", payload={
        "name": "verification-purpose", "head_sha": final_head, "status": "queued",
        "external_id": f"{result['finalization']['evidence_proposal_id']}:{final_head}",
    })
    _github_request(remote, f"pulls/{args.pr_number}/ready_for_review", method="POST", payload={})
    result["finalization"]["aggregate_check_head"] = final_head
    result["finalization"]["aggregate_check_created"] = True
    return result

def _remote_sync_upsert(args: argparse.Namespace, result: dict) -> dict:
    if not args.remote_repository:
        return result
    remote, branch = args.remote_repository, args.branch
    actors = set(args.allowed_actor or [])
    if not actors:
        raise LifecycleError("remote sync mutation requires an approved bot actor allowlist")
    pr = _remote_pr(remote, args.pr_number, purpose="sync", base_branch=args.base_branch, actors=actors) if args.pr_number else None
    remote_head = pr.get("head", {}).get("sha") if pr else _remote_ref(remote, branch)
    if args.expected_sync_head and remote_head != args.expected_sync_head:
        raise LifecycleError("sync PR head changed; refusing remote update")
    if not args.expected_sync_head and remote_head:
        raise LifecycleError("sync branch already exists; supply PR number and exact expected head")
    _push_head(Path(args.repository).resolve(), args.git_remote, branch, remote_head or None)
    head = _git(args.repository, "rev-parse", "HEAD")
    body = f"source_revision: {result['source_revision']}\nbase_revision: {result['base_sha']}\n"
    if pr:
        updated = _github_request(remote, f"pulls/{args.pr_number}", method="PATCH", payload={"body": body})
    else:
        updated = _github_request(remote, "pulls", method="POST", payload={
            "title": "Synchronize verification with released source", "head": branch,
            "base": args.base_branch, "body": body, "draft": False,
        })
        _github_request(remote, f"issues/{updated['number']}/labels", method="POST", payload={"labels": ["verification-sync"]})
    result["pull_request"] = {"number": updated["number"], "head_sha": head, "url": updated.get("html_url")}
    return result


def _remote_finding_upsert(args: argparse.Namespace, finding: dict, head: str) -> dict:
    remote = args.remote_repository
    actors = set(args.allowed_actor or [])
    if not remote or not actors or finding.get("actor") not in actors:
        raise LifecycleError("finding mutation requires explicit repository and trusted actor allowlist")
    if finding.get("repository") != remote or finding.get("base_branch") != args.base_branch:
        raise LifecycleError("finding payload repository/base does not match explicit target")
    key = finding.get("finding_id")
    if not key or not isinstance(finding.get("evidence_refs", []), list):
        raise LifecycleError("finding payload requires a stable finding_id and evidence_refs")
    issues = _github_request(remote, "issues?state=open&labels=verification-finding&per_page=100")
    existing = next((issue for issue in issues if not issue.get("pull_request") and f"finding_id: {key}" in issue.get("body", "")), None)
    evidence = "\n".join(f"- {item}" for item in finding.get("evidence_refs", []))
    body = f"finding_id: {key}\nsource_revision: {finding.get('source_revision', '')}\n\nEvidence:\n{evidence}\n"
    payload = {"title": finding.get("title", "Dependency verification finding"), "body": body}
    if existing:
        updated = _github_request(remote, f"issues/{existing['number']}", method="PATCH", payload=payload)
        action = "updated"
    else:
        updated = _github_request(remote, "issues", method="POST", payload={**payload, "labels": ["verification-finding"]})
        action = "created"
    return {"action": action, "issue_number": updated["number"], "finding_id": key, "head_sha": head,
            "evidence_refs": finding.get("evidence_refs", []), "url": updated.get("html_url")}


def _remote_ledger_pr_upsert(args: argparse.Namespace, result: dict) -> dict:
    remote, branch = args.remote_repository, args.branch
    actors = set(args.allowed_actor or [])
    if not actors:
        raise LifecycleError("remote ledger mutation requires an approved verification bot actor allowlist")
    owner = remote.split("/", 1)[0]
    query = f"pulls?state=open&base={urllib.parse.quote(args.base_branch)}&head={urllib.parse.quote(owner + ':' + branch)}&per_page=100"

    def find_pr() -> dict | None:
        for item in _github_request(remote, query):
            number = item.get("number")
            if not number:
                continue
            labels = {label.get("name") for label in item.get("labels", [])}
            if (item.get("base", {}).get("repo", {}).get("full_name") != remote
                    or item.get("head", {}).get("repo", {}).get("full_name") != remote
                    or item.get("base", {}).get("ref") != args.base_branch
                    or item.get("head", {}).get("ref") != branch
                    or item.get("user", {}).get("login") not in actors):
                raise LifecycleError("existing ledger PR does not match the trusted branch/base/actor")
            if "verification-ledger" not in labels:
                _github_request(remote, f"issues/{number}/labels", method="POST",
                                payload={"labels": sorted(labels | {"verification-ledger"})})
            return _remote_pr(remote, number, purpose="ledger", base_branch=args.base_branch, actors=actors)
        return None

    pr = find_pr()
    head = result["head_sha"]
    body = f"Append-only verification decisions; expected ledger head: {head}\n"
    if pr:
        updated = _github_request(remote, f"pulls/{pr['number']}", method="PATCH", payload={"body": body})
    else:
        try:
            updated = _github_request(remote, "pulls", method="POST", payload={
                "title": "Record dependency verification decisions", "head": branch, "base": args.base_branch,
                "body": body, "draft": False,
            })
        except LifecycleError as exc:
            if "HTTP 422" not in str(exc):
                raise
            # Another append writer created the unique branch/base PR after our
            # lookup; re-read and update that trusted PR rather than lose handoff.
            pr = find_pr()
            if not pr:
                raise LifecycleError("ledger PR creation raced but no trusted matching open PR exists") from exc
            updated = _github_request(remote, f"pulls/{pr['number']}", method="PATCH", payload={"body": body})
        else:
            _github_request(remote, f"issues/{updated['number']}/labels", method="POST", payload={"labels": ["verification-ledger"]})
    result["pull_request"] = {"number": updated["number"], "head_sha": head, "url": updated.get("html_url")}
    return result

def _diff_paths(repo: str | Path, base: str, head: str) -> list[tuple[str, str]]:
    if not _commit_exists(repo, base) or not _commit_exists(repo, head):
        raise LifecycleError("base and head must resolve to commits in the explicit repository")
    out = _git(repo, "diff", "--name-status", "-z", base, head)
    pieces = out.split("\0")
    changes: list[tuple[str, str]] = []
    index = 0
    while index < len(pieces) and pieces[index]:
        status = pieces[index]
        index += 1
        if status.startswith("R") or status.startswith("C"):
            old_path, new_path = pieces[index:index + 2]
            index += 2
            changes.extend(((status, old_path), (status, new_path)))
        else:
            changes.append((status, pieces[index]))
            index += 1
    return changes


def _is_lock(path: str) -> bool:
    return path == Path(path).name and (path in LOCK_PATHS or bool(CANDIDATE_LOCK.fullmatch(path)))


def _ledger_append(base_bytes: bytes, proposed_bytes: bytes) -> bool:
    try:
        validate_ledger(base_bytes, proposed_bytes)
    except ValueError:
        return False
    return len(proposed_bytes) > len(base_bytes)


def _ledger_at(repo: str | Path, ref: str) -> bytes | None:
    result = subprocess.run(["git", "-C", str(repo), "show", f"{ref}:{LEDGER_PATH}"], capture_output=True)
    return result.stdout if result.returncode == 0 else None
def _tree_entry(repo: str | Path, tree: str, path: str) -> bytes:
    result = subprocess.run(
        ["git", "-C", str(repo), "ls-tree", "-z", tree, "--", path],
        capture_output=True,
    )
    if result.returncode:
        raise LifecycleError("cannot inspect tree entry")
    return result.stdout


def _sync_merge_tree(repo: str | Path, base: str, source: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), "merge-tree", "--write-tree", base, source],
        text=True,
        capture_output=True,
    )
    if result.returncode:
        raise LifecycleError("released source conflicts with verification base; leave sync PR open for owner action")
    tree = result.stdout.splitlines()[0].strip() if result.stdout else ""
    if not re.fullmatch(r"[0-9a-f]{40,64}", tree):
        raise LifecycleError("git merge-tree did not produce a valid merged tree")
    return tree


def _lock_packages(repo: str | Path, revision: str, path: str) -> Any:
    result = subprocess.run(["git", "-C", str(repo), "show", f"{revision}:{path}"], capture_output=True)
    if result.returncode:
        raise LifecycleError(f"candidate is missing {path}")
    try:
        document = tomllib.loads(result.stdout.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise LifecycleError(f"invalid PEP 751 lock {path}: {exc}") from exc
    return _canonical(document.get("packages", []))


def _validate_candidate_locks(repo: str | Path, head: str, changed: set[str]) -> None:
    candidates = {path for path in changed if CANDIDATE_LOCK.fullmatch(path)}
    if "pylock.verify.toml" not in changed or "pylock.verify-candidate-3.12.toml" not in candidates:
        raise LifecycleError("candidate proposal must update reference and matching Python 3.12 lock")
    newer = candidates - {"pylock.verify-candidate-3.12.toml"}
    if not newer:
        raise LifecycleError("candidate proposal must include the newest-stable interpreter lock")
    reference_packages = _lock_packages(repo, head, "pylock.verify.toml")
    candidate_packages = _lock_packages(repo, head, "pylock.verify-candidate-3.12.toml")
    if reference_packages != candidate_packages:
        raise LifecycleError("Python 3.12 candidate package/artifact/source selection must match the reference lock")



def _path_at(repo: str | Path, ref: str, path: str) -> bool:
    return subprocess.run(["git", "-C", str(repo), "cat-file", "-e", f"{ref}:{path}"], capture_output=True).returncode == 0




def validate_ledger(base: bytes, proposed: bytes) -> None:
    """Require an exact byte-prefix append of valid, complete JSONL entries."""
    if not isinstance(base, bytes) or not isinstance(proposed, bytes):
        raise TypeError("ledger documents must be bytes")
    if not proposed.startswith(base):
        raise LifecycleError("ledger is append-only: existing bytes must remain an exact prefix")
    if base and not base.endswith(b"\n"):
        raise LifecycleError("existing ledger must end at a complete JSONL record")
    appended = proposed[len(base):]
    if not appended:
        return
    if not appended.endswith(b"\n"):
        raise LifecycleError("appended ledger data must end with a newline")
    for number, raw in enumerate(appended.splitlines(), 1):
        if not raw.strip():
            raise LifecycleError(f"blank ledger line {number} is not allowed")
        try:
            entry = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise LifecycleError(f"invalid appended JSONL record {number}: {exc}") from exc
        if not isinstance(entry, dict):
            raise LifecycleError(f"ledger record {number} must be a JSON object")
        missing = REQUIRED_LEDGER_FIELDS - entry.keys()
        if missing:
            raise LifecycleError(f"ledger record {number} is missing required fields: {', '.join(sorted(missing))}")
        if "evidence_status" in entry:
            raise LifecycleError("evidence_status is computed at read time and must not be persisted")
        if entry["decision"] not in DECISIONS:
            raise LifecycleError(f"unsupported ledger decision {entry['decision']!r}")
        if entry["lane"] not in {"reference", "minimum", "candidate", "boundary"}:
            raise LifecycleError(f"unsupported ledger lane {entry['lane']!r}")
        if entry["stack_hash"] is not None and not re.fullmatch(r"[0-9a-f]{64}", str(entry["stack_hash"])):
            raise LifecycleError("stack_hash must be a SHA-256 hex digest or null before environment capture")
        if not isinstance(entry["lock_digests"], dict) or not isinstance(entry["evidence_refs"], list) or not entry["evidence_refs"]:
            raise LifecycleError("lock_digests and reviewed evidence_refs must be present")
        if not entry["result_id"] or not entry["proposal_id"] or not entry["run_id"] or not isinstance(entry["run_attempt"], int) or entry["run_attempt"] < 1:
            raise LifecycleError("ledger result, proposal, run, and attempt identities must be exact and non-empty")
        if not entry["source_revision"] or not entry["oracle_revision"] or not entry["decided_by"] or not entry["reason"]:
            raise LifecycleError("ledger source/oracle/reviewer/reason fields must be non-empty")
        try:
            date.fromisoformat(entry["date"])
        except (TypeError, ValueError) as exc:
            raise LifecycleError("ledger date must be an ISO-8601 UTC decision date") from exc
        if entry["artifact_url"] is not None and not isinstance(entry["artifact_url"], str):
            raise LifecycleError("artifact_url must be a string or null")
        if entry["artifact_url"] is not None and entry["artifact_url"] not in entry["evidence_refs"]:
            raise LifecycleError("artifact_url must refer to one of the reviewed evidence_refs")
        if "supersedes" in entry and (not isinstance(entry["supersedes"], str) or not entry["supersedes"]):
            raise LifecycleError("supersedes must identify the corrected prior entry")


def refresh_candidate(
    repository: str | Path,
    base_branch: str,
    candidate_branch: str,
    expected_base: str,
    proposal_tree: str | Path,
    *,
    expected_head: str | None = None,
    prior_proposal: dict | None = None,
    next_proposal: dict | None = None,
) -> dict:
    """Rebuild a candidate from the latest verification tree and new lock files.

    Resetting to the protected base preserves all of its ledger bytes and drops
    candidate interpreter locks and the reference lock; reviewer decisions and
    evidence never carry over.
    """
    repo = Path(repository).resolve()
    base = _git(repo, "rev-parse", f"{base_branch}^{{commit}}")
    if base != expected_base:
        raise LifecycleError("verification base moved; refusing candidate refresh")
    candidate_branch = candidate_branch.removeprefix("refs/heads/")
    exists = bool(_git(repo, "branch", "--list", candidate_branch))
    if exists:
        old_head = _git(repo, "rev-parse", f"{candidate_branch}^{{commit}}")
        if not expected_head or old_head != expected_head:
            raise LifecycleError("candidate head must match an explicit expected SHA before refresh")
        _git(repo, "switch", candidate_branch)
        _git(repo, "reset", "--hard", base)
    else:
        _git(repo, "switch", "-c", candidate_branch, base)
    proposal_root = Path(proposal_tree).resolve()
    incoming = sorted(
        path for path in [proposal_root / "pylock.verify.toml", *proposal_root.glob("pylock.verify-candidate-*.toml")]
        if path.is_file()
    )
    names = {path.name for path in incoming}
    if "pylock.verify.toml" not in names or "pylock.verify-candidate-3.12.toml" not in names:
        raise LifecycleError("proposal tree must contain reference and Python 3.12 candidate locks")
    if not any(name.startswith("pylock.verify-candidate-") and name != "pylock.verify-candidate-3.12.toml" for name in names):
        raise LifecycleError("proposal tree must contain the newest-stable interpreter candidate lock")
    for source in incoming:
        shutil.copyfile(source, repo / source.name)
    _git(repo, "add", "--", *(path.name for path in incoming))
    staged = _git(repo, "diff", "--cached", "--name-only").splitlines()
    if not staged or any(not _is_lock(name) or name == "pylock.verify-minimum.toml" for name in staged):
        raise LifecycleError("candidate refresh may stage only reference and candidate-interpreter locks")
    proposal_changed = prior_proposal is not None and next_proposal is not None and proposal_id(prior_proposal) != proposal_id(next_proposal)
    if staged:
        _git(repo, "commit", "-m", "Refresh dependency candidate locks")
    head = _git(repo, "rev-parse", "HEAD")
    _validate_candidate_locks(repo, head, set(staged))
    # A draft candidate is intentionally not eligible for promotion. Evidence
    # and owner approval are invalidated on any proposal identity change.
    return {
        "branch": candidate_branch,
        "base_sha": base,
        "head_sha": head,
        "draft": True,
        "proposal_changed": proposal_changed,
        "evidence_invalidated": proposal_changed or bool(staged),
        "owner_approval_invalidated": proposal_changed or bool(staged),
        "provisional_decisions_carried": False,
    }


def finalize_candidate(
    repository: str | Path,
    base: str,
    head: str,
    source_revision: str,
    inputs: dict,
    evidence: dict,
    review: dict,
) -> dict:
    """Append the owner-reviewed provisional promotion as the final candidate commit."""
    repo = Path(repository).resolve()
    current_head = _git(repo, "rev-parse", f"{head}^{{commit}}")
    if current_head != head:
        raise LifecycleError("candidate head does not equal expected finalization head")
    if proposal_id(inputs) != evidence.get("proposal_id"):
        raise LifecycleError("evidence proposal identity does not match current candidate inputs")
    if evidence.get("source_revision") != inputs.get("source_revision") or evidence.get("oracle_revision") != inputs.get("oracle_revision"):
        raise LifecycleError("evidence source/oracle bindings do not match candidate inputs")
    if evidence.get("lock_digests") != inputs.get("lock_digests"):
        raise LifecycleError("evidence lock digests do not match candidate inputs")
    if evidence.get("failed") or not evidence.get("required_execution_complete", evidence.get("complete", False)):
        raise LifecycleError("candidate cannot be finalized without complete, successful required execution")
    reviewer = review.get("reviewer")
    reason = review.get("reason")
    if not reviewer or not reason:
        raise LifecycleError("owner review action must supply reviewer identity and reason")
    entry = {
        "decision": "promoted",
        "stack_hash": evidence.get("stack_hash"),
        "lane": "candidate",
        "source_revision": evidence["source_revision"],
        "oracle_revision": evidence["oracle_revision"],
        "lock_digests": evidence["lock_digests"],
        "proposal_id": evidence["proposal_id"],
        "result_id": evidence["result_id"],
        "run_id": evidence["run_id"],
        "run_attempt": evidence["run_attempt"],
        "artifact_url": evidence.get("artifact_url"),
        "evidence_refs": evidence.get("evidence_refs") or [evidence["artifact_url"]],
        "decided_by": reviewer,
        "date": review.get("date", date.today().isoformat()),
        "reason": reason,
    }
    ledger_path = repo / LEDGER_PATH
    previous = ledger_path.read_bytes()
    appended = (json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n").encode()
    validate_ledger(previous, previous + appended)
    if _git(repo, "rev-parse", "HEAD") != head:
        raise LifecycleError("candidate head advanced during finalization")
    with ledger_path.open("ab") as stream:
        stream.write(appended)
        stream.flush()
        os.fsync(stream.fileno())
    _git(repo, "add", "--", LEDGER_PATH)
    _git(repo, "commit", "-m", "Record reviewed candidate promotion")
    final_head = _git(repo, "rev-parse", "HEAD")
    validate_diff("candidate", base, final_head, source_revision, repository=repo)
    return {
        "final_head": final_head,
        "provisional": True,
        "decision": "promoted",
        "evidence_proposal_id": evidence["proposal_id"],
        "aggregate_check_required_on_final_head": True,
        "previous_checks_claimed_on_final_head": False,
        "merge_effective_only_after_current_evidence_and_promotion_recheck": True,
    }


def promotion_eligible(evidence: dict, current: dict) -> tuple[bool, str]:
    """Return eligibility and a human-readable reason; optional coverage is not a gate."""
    if not isinstance(evidence, dict) or not isinstance(current, dict):
        return False, "evidence and current state must be objects"
    comparisons = (
        ("source_revision", "released source revision changed"),
        ("oracle_revision", "test/oracle revision changed"),
        ("lock_digests", "effective lock inputs changed"),
        ("scope", "verification scope changed"),
        ("python", "required interpreter set changed"),
        ("interpreters", "required interpreter set changed"),
        ("expected_head", "candidate head changed since evidence was captured"),
    )
    for key, reason in comparisons:
        if key == "expected_head" and evidence.get("final_head_check_completed"):
            continue
        if key in evidence and key in current and evidence[key] != current[key]:
            return False, reason
    if current.get("expected_head") and current.get("candidate_head") != current["expected_head"]:
        return False, "candidate head does not match the expected head SHA"
    if not current.get("verification_contains_release", False):
        return False, "verification branch has not incorporated the current released revision"
    if evidence.get("failed") or evidence.get("conclusions", {}).get("failure"):
        return False, "required evidence contains a failed conclusion"
    if not evidence.get("required_execution_complete", evidence.get("complete", False)):
        return False, "required candidate execution is incomplete"
    if evidence.get("required_review") is False or current.get("required_review") is False:
        return False, "required owner review is missing"
    if evidence.get("source_revision") != current.get("source_revision"):
        return False, "released source revision changed"
    if evidence.get("oracle_revision") != current.get("oracle_revision"):
        return False, "test/oracle revision changed"
    if evidence.get("lock_digests") != current.get("lock_digests"):
        return False, "effective lock inputs changed"
    if evidence.get("scope") != current.get("scope"):
        return False, "verification scope changed"
    return True, "qualifying evidence matches current released source, oracle, locks, scope, and candidate head"


def evidence_status(entry: dict, now: datetime, artifact_exists: bool) -> str:
    """Compute raw bundle availability from a UTC date, 90-day retention, and lookup."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise LifecycleError("now must be timezone-aware")
    decision_date = date.fromisoformat(entry["date"])
    cutoff = datetime.combine(decision_date + timedelta(days=90), datetime.min.time(), tzinfo=timezone.utc)
    now_utc = now.astimezone(timezone.utc)
    if now_utc >= cutoff or not artifact_exists:
        return "raw_evidence_unavailable"
    return "available"


def rejection_reason(labels: Sequence[str], comments: Sequence[Any]) -> str:
    """Extract an explicit owner rejection reason from trusted PR metadata."""
    for label in labels:
        match = re.match(r"(?i)^rejected:\s*(\S.*)$", str(label).strip())
        if match:
            return match.group(1).strip()
    for comment in comments:
        body = comment.get("body", "") if isinstance(comment, dict) else str(comment)
        match = REJECTION_REASON.search(body)
        if match:
            return match.group(1).strip()
    raise LifecycleError("closed candidate has no owner rejection reason (`rejected:` label or structured reason comment)")

def _latest_approved_review(
    reviews: Sequence[dict],
    allowed_reviewers: set[str],
    commits: set[str],
    reason: str | None = None,
) -> bool:
    latest = {}
    decision_states = {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}
    for review in reviews:
        user = review.get("user", {}).get("login")
        if user not in allowed_reviewers or review.get("state") not in decision_states:
            continue
        key = (review.get("submitted_at", ""), int(review.get("id") or 0))
        if user not in latest or key > latest[user][0]:
            latest[user] = (key, review)
    return any(review.get("state") == "APPROVED" and review.get("commit_id") in commits
               and (reason is None or reason in (review.get("body") or ""))
               for _key, review in latest.values())


def _successful_aggregate_check(remote: str, purpose: str, head: str, run: dict, workflow_id: str) -> bool:
    if (run.get("repository", {}).get("full_name") != remote or run.get("head_sha") != head
            or str(run.get("workflow_id")) != str(workflow_id) or run.get("conclusion") != "success"
            or not run.get("check_suite_id")):
        return False
    external_id = f"{purpose}:{run.get('id')}:{run.get('run_attempt')}:{head}"
    checks = _github_request(remote, f"commits/{head}/check-runs?per_page=100").get("check_runs", [])
    matching = [
        check for check in checks
        if check.get("name") == "verification-purpose"
        and check.get("external_id") == external_id
        and check.get("head_sha") == head
        and check.get("app", {}).get("slug") == "github-actions"
        and check.get("check_suite", {}).get("id") == run.get("check_suite_id")
    ]
    latest = max(matching, key=lambda check: (check.get("completed_at") or "", int(check.get("id") or 0)), default=None)
    return bool(latest and latest.get("status") == "completed" and latest.get("conclusion") == "success")


def _comment_matches_issue(comment: dict, repository: str, issue_number: int) -> bool:
    expected = f"/repos/{repository}/issues/{issue_number}"
    return urllib.parse.urlsplit(comment.get("issue_url", "")).path.rstrip("/") == expected

def _latest_owner_approval(reviews: Sequence[dict], allowed_reviewers: set[str], commits: set[str]) -> dict | None:
    decision_states = {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}
    latest = {}
    for review in reviews:
        user = review.get("user", {}).get("login")
        if user not in allowed_reviewers or review.get("state") not in decision_states:
            continue
        key = (review.get("submitted_at", ""), int(review.get("id") or 0))
        if user not in latest or key > latest[user][0]:
            latest[user] = (key, review)
    eligible = [
        review for _key, review in latest.values()
        if review.get("state") == "APPROVED" and review.get("commit_id") in commits
        and (review.get("body") or "").strip()
    ]
    return max(eligible, key=lambda review: (review.get("submitted_at", ""), int(review.get("id") or 0)), default=None)


def proposal_decision(candidate: dict, ledger: Sequence[dict], closed_prs: Sequence[dict], *, reconsider: bool = False) -> dict:
    """Deduplicate by captured proposal identity, including closed PRs awaiting ledger merge."""
    identity = proposal_id(candidate)
    if reconsider:
        return {"action": "propose", "proposal_id": identity, "reason": "explicit owner reconsideration"}
    for entry in ledger:
        if entry.get("decision") == "rejected" and entry.get("proposal_id") == identity:
            return {"action": "summary", "proposal_id": identity, "reason": "unchanged proposal already rejected"}
    for pr in closed_prs:
        if pr.get("state") != "closed" or pr.get("merged"):
            continue
        if pr.get("purpose") != "candidate" or pr.get("proposal_id") != identity:
            continue
        reason = rejection_reason(pr.get("labels", []), pr.get("comments", []))
        return {"action": "summary", "proposal_id": identity, "reason": f"closed rejected proposal awaiting ledger record: {reason}"}
    return {"action": "propose", "proposal_id": identity, "reason": "new or changed proposal"}


def _read_json(path: str | Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LifecycleError(f"cannot read JSON data {path}: {exc}") from exc


def _write_json(path: str | Path, value: Any) -> None:
    Path(path).write_text(json.dumps(value, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def _trust_pr(pr: dict, *, repository: str, base_branch: str, allowed_actors: set[str], purpose: str) -> tuple[str, str]:
    if pr.get("repository") != repository:
        raise LifecycleError("PR repository does not match the explicitly selected repository")
    if pr.get("base") != base_branch:
        raise LifecycleError("PR base branch does not match the explicitly selected base branch")
    if pr.get("purpose") != purpose:
        raise LifecycleError("PR purpose does not match the requested lifecycle action")
    if pr.get("actor") not in allowed_actors:
        raise LifecycleError("PR actor is not an approved verification bot identity")
    head = pr.get("head_sha")
    base = pr.get("base_sha")
    if not head or not base:
        raise LifecycleError("PR metadata must include immutable head_sha and base_sha")
    return base, head


def _cmd_check_pr(args: argparse.Namespace) -> dict:
    if args.pr_number:
        if not args.remote_repository:
            raise LifecycleError("GitHub PR validation requires explicit --remote-repository")
        pr = _remote_pr(args.remote_repository, args.pr_number, purpose=args.purpose,
                        base_branch=args.base_branch, actors=set(args.allowed_actor))
        base = pr.get("base", {}).get("sha", "")
        head = pr.get("head", {}).get("sha", "")
        if _remote_ref(args.remote_repository, args.base_branch) != base:
            raise LifecycleError("PR base moved while trusted purpose validation was running")
        fetch = subprocess.run([
            "git", "-C", args.repository, "fetch", args.git_remote,
            f"+refs/heads/{args.base_branch}:refs/lifecycle/pr-base",
            f"+refs/pull/{args.pr_number}/head:refs/lifecycle/pr-head",
        ], capture_output=True)
        if fetch.returncode or _git(args.repository, "rev-parse", "refs/lifecycle/pr-base") != base or _git(args.repository, "rev-parse", "refs/lifecycle/pr-head") != head:
            raise LifecycleError("could not fetch exact trusted PR base/head commits")
        if args.purpose == "sync" and not args.source_revision:
            raise LifecycleError("sync PR validation requires the exact released source revision")
        source = args.source_revision or base
    else:
        if not args.pr_data:
            raise LifecycleError("supply --pr-number with remote repository or a normalized --pr-data JSON file")
        pr = _read_json(args.pr_data)
        base, head = _trust_pr(pr, repository=args.remote_repository or args.repository,
                               base_branch=args.base_branch, allowed_actors=set(args.allowed_actor), purpose=args.purpose)
        if args.purpose == "sync" and not args.source_revision:
            raise LifecycleError("sync PR validation requires the exact released source revision")
        source = args.source_revision or pr.get("source_revision", base)
    if args.expected_head and head != args.expected_head:
        raise LifecycleError("PR head does not match expected head SHA")
    if args.expected_base and base != args.expected_base:
        raise LifecycleError("PR base does not match expected base SHA")
    validate_diff(args.purpose, base, head, source, repository=args.repository)
    return {"valid": True, "purpose": args.purpose, "repository": args.remote_repository or args.repository,
            "base_branch": args.base_branch, "base_sha": base, "head_sha": head,
            "actor": pr.get("user", {}).get("login", pr.get("actor"))}
def prepare_verification(
    purpose: str,
    source_revision: str,
    verification_revision: str,
    control_revision: str,
    run_id: str,
    run_attempt: int,
    output: str | Path,
    *,
    repository: str,
    base_branch: str,
    workflow_id: str,
    oracle_revision: str | None = None,
    newest_python: str = "3.14",
    evidence_input: str | Path | None = None,
    boundary_manifest: str | Path | None = None,
    lock_source: str | Path | None = None,
    source_handoff: str | Path | None = None,
    verification_path: str | None = None,
    batch_size: int = 50,
    proposal_inputs: str | Path | None = None,
) -> dict:
    """Write immutable lane descriptors for a trusted verification run."""
    if purpose not in {"candidate", "sync", "ledger"}:
        raise LifecycleError(f"unsupported verification purpose {purpose!r}")
    for label, revision in (("source", source_revision), ("verification", verification_revision), ("control", control_revision), ("oracle", oracle_revision or source_revision)):
        if not re.fullmatch(r"[0-9a-f]{40,64}", revision):
            raise LifecycleError(f"{label} revision must be a full immutable commit SHA")
    if (not repository or not base_branch or not run_id or run_attempt < 1 or batch_size < 1
            or not re.fullmatch(r"\d+", str(workflow_id))):
        raise LifecycleError("repository, base branch, numeric workflow/run identity, positive attempt, and batch size are required")
    lanes: list[dict] = []
    if purpose == "candidate":
        lanes = [
            {"lane": "candidate", "python": "3.12", "scope": "full"},
            {"lane": "candidate", "python": newest_python, "scope": "full"},
        ]
    elif purpose == "sync":
        lanes = [
            {"lane": "reference", "python": "3.12", "scope": "full"},
            {"lane": "minimum", "python": "3.12", "scope": "full"},
        ]
    evidence = _read_json(evidence_input) if evidence_input else None
    boundary_pairs = []
    boundary_disposition = {"status": "accounted", "runnable_pairs": 0}
    if not boundary_manifest and purpose in {"candidate", "sync"}:
        raise LifecycleError("candidate/sync execution requires an explicit boundary manifest, including an empty-pairs manifest")
    if boundary_manifest:
        manifest = _read_json(boundary_manifest)
        if not isinstance(manifest, dict) or manifest.get("source_revision") != source_revision:
            raise LifecycleError("boundary manifest is not bound to the immutable source revision")
        boundary_pairs = manifest.get("pairs")
        if not isinstance(boundary_pairs, list):
            raise LifecycleError("boundary manifest pairs must be an array")
        boundary_disposition = {"status": "accounted", "runnable_pairs": len(boundary_pairs)}
    batches = [boundary_pairs[index:index + batch_size] for index in range(0, len(boundary_pairs), batch_size)]
    lock_sources = _read_json(lock_source) if lock_source else {}
    if purpose in {"candidate", "sync"} and (not isinstance(lock_sources, dict) or not verification_path):
        raise LifecycleError("execution descriptors require lock-source mappings and verification checkout path")
    boundary_source = None
    if batches and purpose in {"candidate", "sync"}:
        boundary_source = lock_sources.get("boundary:3.12")
        if not isinstance(boundary_source, dict):
            raise LifecycleError("runnable boundary batches require the boundary:3.12 lock source")
        blob_sha = boundary_source.get("blob_sha", boundary_source.get("git_blob_sha"))
        if not all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40,64}", value)
                   for value in (blob_sha, boundary_source.get("original_digest"), boundary_source.get("effective_digest"))):
            raise LifecycleError("boundary lock source requires immutable blob SHA and original/effective digests")
        if not boundary_source.get("lock_path") or not boundary_source.get("env_name"):
            raise LifecycleError("boundary lock source requires lock_path and env_name")
    source_manifest = _read_json(source_handoff) if source_handoff else None
    if source_manifest is not None:
        if not isinstance(source_manifest, dict):
            raise LifecycleError("source handoff must be a JSON object")
        forbidden_keys = {"token", "password", "private_key", "credential", "credentials", "secret", "auth"}
        if any(str(key).lower() in forbidden_keys for key in source_manifest):
            raise LifecycleError("source handoff may not contain credentials or credential configuration")
    proposal_data = _read_json(proposal_inputs) if proposal_inputs else None
    if purpose == "candidate":
        if not isinstance(proposal_data, dict):
            raise LifecycleError("candidate verification requires immutable proposal inputs")
        if proposal_data.get("source_revision") != source_revision or proposal_data.get("oracle_revision", source_revision) != (oracle_revision or source_revision):
            raise LifecycleError("proposal inputs do not match the exact source and oracle revisions")
    descriptor = {
        "schema_version": 1,
        "purpose": purpose,
        "repository": repository,
        "base_branch": base_branch,
        "source_revision": source_revision,
        "oracle_revision": oracle_revision or source_revision,
        "verification_revision": verification_revision,
        "control_revision": control_revision,
        "run_id": run_id,
        "run_attempt": run_attempt,
        "proposal_inputs": proposal_data,
        "proposal_id": proposal_id(proposal_data) if purpose == "candidate" else None,
        "workflow_id": str(workflow_id),
        "lanes": lanes,
        "source_handoff": source_manifest,
        "verification_path": verification_path,
        "boundary": {"status": boundary_disposition["status"], "runnable_pairs": len(boundary_pairs), "batches": batches},
        "evidence_input": evidence,
    }
    for lane in lanes:
        lane["job_name"] = f"{lane['lane']}-{lane.get('python', 'all')}"
        key = f"{lane['lane']}:{lane.get('python', '')}"
        source = lock_sources.get(key)
        if purpose != "ledger":
            if not isinstance(source, dict):
                raise LifecycleError(f"lock-source input missing lane {key}")
            blob_sha = source.get("blob_sha", source.get("git_blob_sha"))
            original_digest = source.get("original_digest")
            lock_path = source.get("lock_path", source.get("path"))
            env_name = source.get("env_name")
            effective_digest = source.get("effective_digest")
            if not all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40,64}", value) for value in (blob_sha, original_digest, effective_digest)):
                raise LifecycleError(f"lock source for {key} requires immutable blob SHA and original/effective digests")
            if not lock_path or not env_name:
                raise LifecycleError(f"lock source for {key} requires lock_path and env_name")
            lane["lock_source"] = source
            lane["env_name"] = env_name
            lane["verification_path"] = verification_path
    descriptor["lock_digests"] = {
        lane["python"]: lane["lock_source"]["effective_digest"]
        for lane in lanes if lane["lane"] in {"candidate", "sync"}
    }
    if purpose == "candidate":
        descriptor["proposal_inputs"] = {**proposal_data, "lock_digests": descriptor["lock_digests"]}
    lane_jobs = [lane["job_name"] for lane in lanes]
    boundary_jobs = [f"boundary-batch-{index:03d}" for index in range(1, len(batches) + 1)]
    descriptor["required_jobs"] = lane_jobs + boundary_jobs if purpose != "ledger" else ["ledger-purpose"]
    if (Path(output) / "verification-descriptor.json").exists():
        raise LifecycleError("descriptor output already exists; immutable run descriptors are never overwritten")
    root = Path(output)
    root.mkdir(parents=True, exist_ok=True)
    _write_json(root / "verification-descriptor.json", descriptor)
    lane_root = root / "lanes"
    lane_root.mkdir(exist_ok=True)
    for lane in lanes:
        _write_json(lane_root / f"{lane['job_name']}.json", {**descriptor, **lane})
    if boundary_source is not None:
        for index, batch in enumerate(batches, start=1):
            batch_name = f"boundary-batch-{index:03d}"
            _write_json(lane_root / f"{batch_name}.json", {
                **descriptor, "job_name": batch_name, "lane": "boundary", "python": "3.12",
                "scope": "backend-list", "lock_source": boundary_source,
                "env_name": boundary_source["env_name"], "verification_path": verification_path, "pairs": batch,
            })
    return descriptor


def aggregate_verification(
    purpose: str,
    required_results: dict,
    *,
    repository: str,
    workflow_id: str,
    run_id: str,
    run_attempt: int,
    head_sha: str,
    required_jobs: Sequence[str],
) -> dict:
    """Aggregate only the explicitly expected jobs; absent and invalid results fail closed."""
    if purpose not in {"candidate", "sync", "ledger"}:
        raise LifecycleError(f"unsupported verification purpose {purpose!r}")
    expected = {"repository": repository, "workflow_id": str(workflow_id), "run_id": str(run_id),
                "run_attempt": run_attempt, "head_sha": head_sha, "purpose": purpose}
    if not isinstance(required_results, dict):
        raise LifecycleError("required-results input must be an object")
    jobs = required_jobs
    results = required_results.get("results")
    if (not isinstance(jobs, list) or not jobs or any(not isinstance(job, str) or not job for job in jobs)
            or len(set(jobs)) != len(jobs) or not isinstance(results, dict)):
        raise LifecycleError("trusted required_jobs must be a non-empty unique string list and results must be an object")
    missing = sorted(set(jobs) - results.keys())
    failures = []
    completed = []
    for job_name in jobs:
        if job_name not in results:
            continue
        result = results[job_name]
        if not isinstance(result, dict):
            failures.append({"job": job_name, "reason": "required result artifact is not an object"})
            continue
        identity = {key: result.get(key) for key in expected}
        if identity != expected:
            failures.append({"job": job_name, "reason": "artifact workflow/run/head/repository/purpose identity mismatch"})
            continue
        if result.get("conclusion") != "success" or result.get("complete") is not True:
            failures.append({"job": job_name, "reason": "required job is incomplete or unsuccessful", "conclusion": result.get("conclusion")})
            continue
        bundle = result.get("bundle", result)
        if not isinstance(bundle, dict) or not isinstance(bundle.get("result_id"), str) or not bundle["result_id"]:
            failures.append({"job": job_name, "reason": "required result bundle is missing its attempt-bound result_id"})
            continue
        completed.append(job_name)
    status = "success" if not missing and not failures else "failure"
    return {"schema_version": 1, **expected, "conclusion": status, "missing_jobs": missing, "failures": failures,
            "required_jobs": jobs, "completed_jobs": sorted(completed)}


def _cmd_discover(args: argparse.Namespace) -> dict:
    repo = Path(args.repository).resolve()
    actual = _git(repo, "rev-parse", f"{args.base_branch}^{{commit}}")
    if actual != args.expected_head:
        raise LifecycleError("verification base moved; refusing stale discovery mutation")
    inputs = _read_json(args.inputs)
    ledger = _read_json(args.ledger) if args.ledger and Path(args.ledger).exists() else []
    if args.remote_repository:
        if not args.allowed_actor or not args.required_reviewer:
            raise LifecycleError("remote discovery requires approved bot actors and owner reviewers")
        closed = _remote_closed_candidates(args.remote_repository, args.base_branch,
                                           set(args.allowed_actor), set(args.required_reviewer))
    else:
        closed = _read_json(args.closed_prs) if args.closed_prs else []
    decision = proposal_decision(inputs, ledger, closed, reconsider=args.reconsider)
    decision.update({"base_branch": args.base_branch, "expected_head": args.expected_head,
                     "repository": args.remote_repository or args.repository, "source_revision": inputs.get("source_revision"),
                     "proposal_inputs": inputs})
    if args.finalize_evidence:
        _git(repo, "switch", args.candidate_branch)
        if _git(repo, "rev-parse", "HEAD") != args.expected_candidate_head:
            raise LifecycleError("candidate branch does not point at the supplied expected head")
        evidence = _read_json(args.finalize_evidence)
        review = _read_json(args.owner_review) if args.owner_review else {}
        if not args.candidate_branch or not args.expected_candidate_head:
            raise LifecycleError("candidate finalization requires candidate branch and expected candidate head")
        if args.remote_repository:
            if not args.pr_number:
                raise LifecycleError("remote candidate finalization requires its explicitly identified PR number")
            reviews = _github_paginated(args.remote_repository, f"pulls/{args.pr_number}/reviews")
            reviewers = set(args.required_reviewer or [])
            approved = _latest_owner_approval(reviews, reviewers, {args.expected_candidate_head})
            if not approved:
                raise LifecycleError("current owner approval/reason from an allowlisted reviewer is missing")
            review = {
                "reviewer": approved["user"]["login"],
                "reason": (approved.get("body") or "").strip(),
                "review_id": approved.get("id"),
                "reviewed_at": approved.get("submitted_at"),
            }
        decision["finalization"] = finalize_candidate(
            repo, args.expected_head, args.expected_candidate_head, evidence.get("source_revision", inputs["source_revision"]),
            inputs, evidence, review,
        )
        decision = _remote_finalize_candidate(args, decision)
    elif decision["action"] == "propose" and args.proposal_tree:
        if not args.candidate_branch:
            raise LifecycleError("candidate creation/refresh requires an explicit candidate branch")
        old_inputs = _read_json(args.prior_inputs) if args.prior_inputs else None
        decision["candidate"] = refresh_candidate(
            repo, args.base_branch, args.candidate_branch, args.expected_head, args.proposal_tree,
            expected_head=args.expected_candidate_head, prior_proposal=old_inputs, next_proposal=inputs,
        )
        if args.remote_repository:
            decision = _remote_candidate_upsert(args, decision)
    if args.output:
        _write_json(args.output, decision)
    return decision


def _entry_from_github(args: argparse.Namespace) -> dict:
    remote = args.remote_repository
    reviewers = set(args.required_reviewer or [])
    if not remote or not reviewers or not args.evidence:
        raise LifecycleError("decision creation requires remote repository, evidence, and owner-reviewer allowlist")
    evidence = _read_json(args.evidence)
    if args.closed_pr_number:
        pr = _remote_pr(remote, args.closed_pr_number, purpose="candidate", base_branch=args.base_branch, actors=set(args.allowed_actor or []))
        if pr.get("state") != "closed" or pr.get("merged_at"):
            raise LifecycleError("rejection recording requires a closed, unmerged candidate PR")
        body = pr.get("body") or ""
        proposal_match = re.search(r"(?im)^proposal_id:\s*([0-9a-f]{64})\s*$", body)
        inputs_match = re.search(r"(?im)^verification_inputs_json:\s*(\{.*\})\s*$", body)
        if not proposal_match or not inputs_match:
            raise LifecycleError("candidate PR lacks captured proposal identity and lock selections")
        captured = json.loads(inputs_match.group(1))
        identity = proposal_id(captured)
        if proposal_match.group(1) != identity or evidence.get("proposal_id") != identity:
            raise LifecycleError("candidate PR and evidence proposal identities differ")
        if evidence.get("head_sha") != pr.get("head", {}).get("sha"):
            raise LifecycleError("rejection evidence is not bound to the closed candidate head")
        labels = [item.get("name", "") for item in pr.get("labels", [])]
        timeline = _github_paginated(remote, f"issues/{args.closed_pr_number}/timeline")
        comments = _github_paginated(remote, f"issues/{args.closed_pr_number}/comments")
        reason, decided_by = "", ""
        for label in labels:
            if label.lower().startswith("rejected:"):
                event = next((event for event in timeline if event.get("event") == "labeled"
                              and event.get("label", {}).get("name") == label
                              and event.get("actor", {}).get("login") in reviewers), None)
                if event:
                    reason, decided_by = label.split(":", 1)[1].strip(), event["actor"]["login"]
                    break
        if not reason:
            for comment in comments:
                match = REJECTION_REASON.search(comment.get("body", ""))
                actor = comment.get("user", {}).get("login")
                if match and actor in reviewers:
                    reason, decided_by = match.group(1).strip(), actor
                    break
        if not reason:
            raise LifecycleError("closed candidate has no rejection reason from an owner label/comment")
        decision, lane = "rejected", "candidate"
        source, oracle = captured.get("source_revision"), captured.get("oracle_revision")
        locks = captured.get("lock_digests", evidence.get("lock_digests", {}))
    else:
        if not args.issue_number or not args.review_comment_id or args.decision not in {"finding_dispositioned", "boundary_moved"}:
            raise LifecycleError("manual disposition requires issue number, reviewed comment, and disposition decision")
        issue = _github_request(remote, f"issues/{args.issue_number}")
        repo_name = issue.get("repository", {}).get("full_name")
        if repo_name not in {None, remote}:
            raise LifecycleError("disposition issue is not in the explicit repository")
        labels = {item.get("name") for item in issue.get("labels", [])}
        if args.decision == "finding_dispositioned" and "verification-finding" not in labels:
            raise LifecycleError("finding disposition requires a verification-finding issue")
        comment = _github_request(remote, f"issues/comments/{args.review_comment_id}")
        if not _comment_matches_issue(comment, remote, args.issue_number):
            raise LifecycleError("manual disposition comment is not attached to the explicitly selected issue")
        decided_by = comment.get("user", {}).get("login", "")
        match = re.search(rf"(?im)^\s*{re.escape(args.decision)}:\s*(\S.*)$", comment.get("body", ""))
        if decided_by not in reviewers or not match:
            raise LifecycleError("manual disposition must be an owner-authored structured comment")
        reason = match.group(1).strip()
        decision = args.decision
        lane = evidence.get("lane", "boundary" if decision == "boundary_moved" else "reference")
        source, oracle = evidence.get("source_revision"), evidence.get("oracle_revision")
        locks = evidence.get("lock_digests", {})
        identity = evidence.get("proposal_id") or proposal_id({
            "source_revision": source, "oracle_revision": oracle, "interpreters": sorted(locks), "lock_selections": locks,
        })
    run_id, attempt = evidence.get("run_id"), evidence.get("run_attempt")
    if not run_id or not isinstance(attempt, int) or not evidence.get("result_id"):
        raise LifecycleError("evidence artifact must contain exact result/run/attempt identity")
    run = _github_request(remote, f"actions/runs/{run_id}")
    if (run.get("repository", {}).get("full_name") != remote
            or str(run.get("run_attempt")) != str(attempt)
            or run.get("head_sha") != evidence.get("head_sha")
            or evidence.get("repository") != remote
            or not evidence.get("evidence_refs")):
        raise LifecycleError("evidence workflow/run/repository/attempt/head references do not match GitHub")
    entry = {
        "decision": decision, "stack_hash": evidence.get("stack_hash"), "lane": lane,
        "source_revision": source, "oracle_revision": oracle, "lock_digests": locks,
        "proposal_id": identity, "result_id": evidence["result_id"], "run_id": str(run_id),
        "run_attempt": attempt, "artifact_url": evidence.get("artifact_url"),
        "evidence_refs": evidence["evidence_refs"], "decided_by": decided_by,
        "date": datetime.now(timezone.utc).date().isoformat(), "reason": reason,
    }
    validate_ledger(b"", (json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n").encode())
    return entry
def _cmd_record(args: argparse.Namespace) -> dict:
    repo = Path(args.repository).resolve()
    if args.entries:
        proposed_lines = Path(args.entries).read_bytes()
    else:
        entry = _entry_from_github(args)
        proposed_lines = (json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n").encode()
    if not proposed_lines.endswith(b"\n"):
        raise LifecycleError("proposed ledger entries must end in newline")
    validate_ledger(b"", proposed_lines)
    if not args.remote_repository:
        branch_head = _git(repo, "rev-parse", f"{args.branch}^{{commit}}")
        if branch_head != args.expected_head:
            raise LifecycleError("ledger branch head differs from expected head SHA")
        if args.expected_base and not _is_ancestor(repo, args.expected_base, branch_head):
            raise LifecycleError("ledger branch no longer descends from expected base SHA")
        _git(repo, "switch", args.branch)
        ledger_path = repo / LEDGER_PATH
        base_bytes = ledger_path.read_bytes() if ledger_path.exists() else b""
        validate_ledger(base_bytes, base_bytes + proposed_lines)
        ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with ledger_path.open("ab") as stream:
            stream.write(proposed_lines)
            stream.flush()
            os.fsync(stream.fileno())
        _git(repo, "add", "--", LEDGER_PATH)
        _git(repo, "commit", "-m", "Record verification decision")
        return {"recorded": True, "attempt": 1, "head_sha": _git(repo, "rev-parse", "HEAD"),
                "entries": len(proposed_lines.splitlines())}
    remote = args.remote_repository
    if args.expected_base and _remote_ref(remote, args.base_branch) != args.expected_base:
        raise LifecycleError("verification base changed; refusing ledger PR update against stale base")
    if args.expected_head and _remote_ref(remote, args.branch) not in {"", args.expected_head}:
        # Expected-head conflict is retried from the current rolling head below;
        # the append remains safe because it is validated against the new prefix.
        pass
    evidence_output = Path(args.evidence_output) if args.evidence_output else None
    for attempt in range(1, MAX_LEDGER_ATTEMPTS + 1):
        remote_head = _remote_ref(remote, args.branch)
        if remote_head:
            fetch = subprocess.run(["git", "-C", str(repo), "fetch", args.git_remote,
                                    f"+refs/heads/{args.branch}:refs/lifecycle/ledger"], capture_output=True)
            if fetch.returncode or _git(repo, "rev-parse", "refs/lifecycle/ledger") != remote_head:
                continue
            start = remote_head
        else:
            start = args.expected_base or _remote_ref(remote, args.base_branch)
            if not start:
                raise LifecycleError("rolling ledger branch is absent and no expected verification base was supplied")
        _git(repo, "switch", "-C", args.branch, start)
        ledger_path = repo / LEDGER_PATH
        base_bytes = ledger_path.read_bytes() if ledger_path.exists() else b""
        validate_ledger(base_bytes, base_bytes + proposed_lines)
        ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with ledger_path.open("ab") as stream:
            stream.write(proposed_lines)
            stream.flush()
            os.fsync(stream.fileno())
        _git(repo, "add", "--", LEDGER_PATH)
        _git(repo, "commit", "-m", "Record verification decision")
        pushed = subprocess.run(
            ["git", "-C", str(repo), "push", f"--force-with-lease=refs/heads/{args.branch}:{remote_head}",
             args.git_remote, f"HEAD:refs/heads/{args.branch}"], capture_output=True,
        )
        if pushed.returncode:
            continue
        result = {"recorded": True, "attempt": attempt, "head_sha": _git(repo, "rev-parse", "HEAD"),
                  "entries": len(proposed_lines.splitlines())}
        _remote_ledger_pr_upsert(args, result)
        return result
    if evidence_output:
        evidence_output.write_bytes(proposed_lines)
    return {"recorded": False, "attempts": MAX_LEDGER_ATTEMPTS,
            "proposed_entries": proposed_lines.decode("utf-8"),
            "proposed_entries_path": str(evidence_output) if evidence_output else None,
            "reason": "rolling ledger branch changed on all bounded append attempts; proposed entries retained as evidence"}
def _cmd_sync_merge_green(args: argparse.Namespace) -> dict:
    if (not args.remote_repository or not args.pr_number or not args.expected_sync_head or not args.allowed_actor
            or not args.workflow_id or not args.verification_run_id or not args.run_attempt):
        raise LifecycleError("green sync merge requires PR/head, bot actor, workflow ID, and exact completed run/attempt")
    remote = args.remote_repository
    pr = _remote_pr(remote, args.pr_number, purpose="sync", base_branch=args.base_branch, actors=set(args.allowed_actor))
    head = pr.get("head", {}).get("sha")
    if head != args.expected_sync_head or pr.get("base", {}).get("sha") != args.expected_base:
        raise LifecycleError("sync PR head/base changed; leaving the PR open")
    main_sha = _remote_ref(remote, args.main_ref)
    verification_sha = _remote_ref(remote, args.base_branch)
    if main_sha != args.source_revision or verification_sha != args.expected_base:
        raise LifecycleError("main or verification advanced; refresh the sync PR before merge")
    run = _github_request(remote, f"actions/runs/{args.verification_run_id}")
    if (str(run.get("id")) != str(args.verification_run_id)
            or str(run.get("workflow_id")) != str(args.workflow_id)
            or str(run.get("run_attempt")) != str(args.run_attempt)
            or run.get("head_sha") != head or run.get("conclusion") != "success"
            or not _successful_aggregate_check(remote, "sync", head, run, str(args.workflow_id))):
        raise LifecycleError("sync PR lacks the exact successful workflow/attempt aggregate check")
    repo = Path(args.repository).resolve()
    fetch = subprocess.run([
        "git", "-C", str(repo), "fetch", args.git_remote,
        f"+refs/heads/{args.base_branch}:refs/lifecycle/sync-base",
        f"+refs/heads/{args.main_ref}:refs/lifecycle/sync-main",
        f"+refs/pull/{args.pr_number}/head:refs/lifecycle/sync-head",
    ], capture_output=True)
    if fetch.returncode:
        raise LifecycleError("could not re-read exact sync/main/verification Git commits")
    if (_git(repo, "rev-parse", "refs/lifecycle/sync-base") != verification_sha
            or _git(repo, "rev-parse", "refs/lifecycle/sync-main") != main_sha
            or _git(repo, "rev-parse", "refs/lifecycle/sync-head") != head):
        raise LifecycleError("sync/main/verification refs changed during merge recheck")
    validate_diff("sync", verification_sha, head, main_sha, repository=repo)
    latest_pr = _remote_pr(remote, args.pr_number, purpose="sync", base_branch=args.base_branch, actors=set(args.allowed_actor))
    if latest_pr.get("head", {}).get("sha") != head or _remote_ref(remote, args.main_ref) != main_sha or _remote_ref(remote, args.base_branch) != verification_sha:
        raise LifecycleError("sync freshness changed immediately before expected-head merge")
    merged = _github_request(remote, f"pulls/{args.pr_number}/merge", method="PUT",
                             payload={"sha": head, "merge_method": "merge"})
    if merged.get("merged") is not True:
        raise LifecycleError("GitHub did not merge sync PR at its expected head")
    return {"merged": True, "purpose": "sync", "expected_head_sha": head, "main_sha": main_sha,
            "verification_sha": verification_sha, "merge_commit_sha": merged.get("sha")}
def _cmd_sync(args: argparse.Namespace) -> dict:
    if args.merge_if_green:
        return _cmd_sync_merge_green(args)
    repo = Path(args.repository).resolve()
    current_base = _git(repo, "rev-parse", f"{args.base_branch}^{{commit}}")
    if current_base != args.expected_base:
        raise LifecycleError("verification base moved; refusing stale sync mutation")
    if args.remote_repository:
        remote_base = _remote_ref(args.remote_repository, args.base_branch)
        if remote_base != args.expected_base:
            raise LifecycleError("remote verification branch moved; refusing sync mutation")
    source = _git(repo, "rev-parse", f"{args.source_revision}^{{commit}}")
    branch = args.branch
    if _git(repo, "branch", "--list", branch):
        existing_head = _git(repo, "rev-parse", f"{branch}^{{commit}}")
        if not args.expected_sync_head or existing_head != args.expected_sync_head:
            raise LifecycleError("existing sync branch requires its exact expected head before refresh")
        _git(repo, "switch", branch)
        _git(repo, "reset", "--hard", current_base)
    else:
        _git(repo, "switch", "-c", branch, current_base)
    if source != current_base:
        merge = subprocess.run(["git", "-C", str(repo), "merge", "--no-commit", "--no-ff", source], text=True, capture_output=True)
        if merge.returncode:
            _git(repo, "merge", "--abort", check=False)
            return {"synced": False, "conflict": True, "branch": branch, "base_sha": current_base, "source_revision": source, "message": "merge conflict retained for owner action; no lock rewrite attempted"}
        _git(repo, "commit", "-m", f"Merge released source {source[:12]}")
    lock_root = Path(args.lock_tree).resolve() if args.lock_tree else None
    if lock_root:
        lock_files = sorted(path for path in lock_root.glob("pylock.verify*.toml") if path.is_file())
        if not lock_files or any(not _is_lock(path.name) or path.name not in INITIAL_LOCKS for path in lock_files):
            raise LifecycleError("sync lock input may contain reference/minimum locks only")
        for path in lock_files:
            shutil.copyfile(path, repo / path.name)
        _git(repo, "add", "--", *(path.name for path in lock_files))
    if args.bootstrap:
        if _ledger_at(repo, current_base) is not None or any(_path_at(repo, current_base, name) for name in INITIAL_LOCKS):
            raise LifecycleError("bootstrap is allowed only when both ledger and initial verification locks are absent on base")
        ledger_path = repo / LEDGER_PATH
        if _path_at(repo, "HEAD", LEDGER_PATH):
            raise LifecycleError("second bootstrap attempt cannot modify an existing ledger")
        ledger_path.parent.mkdir(parents=True, exist_ok=True)
        ledger_path.write_bytes(b"")
        _git(repo, "add", "--", LEDGER_PATH)
    changed = _git(repo, "diff", "--cached", "--name-only").splitlines()
    if changed:
        if any(path != LEDGER_PATH and path not in INITIAL_LOCKS for path in changed):
            raise LifecycleError("sync generated an unapproved path")
        _git(repo, "commit", "-m", "Adjust verification locks for released inputs")
    result = {
        "synced": True, "branch": branch, "base_sha": current_base, "source_revision": source,
        "head_sha": _git(repo, "rev-parse", "HEAD"),
        "lock_adjustment": "provided locks are applied without upgrade; no resolver is invoked",
        "bootstrap": args.bootstrap, "ledger_bootstrap_empty": args.bootstrap,
    }
    return _remote_sync_upsert(args, result)
def _cmd_promote(args: argparse.Namespace) -> dict:
    if os.environ.get("VERIFICATION_PROMOTION_ENABLED", "").lower() != "true":
        raise LifecycleError("promotion disabled: owner decision required; set VERIFICATION_PROMOTION_ENABLED=true only after accepting the documented cross-ref race or authorizing serialization")
    if (not args.remote_repository or not args.pr_number or not args.allowed_actor
            or not args.final_head_run_id or not args.final_head_run_attempt):
        raise LifecycleError("guarded promotion requires repository, PR, bot actor, and exact final-head workflow run/attempt")
    remote = args.remote_repository
    actors = set(args.allowed_actor)
    pr = _remote_pr(remote, args.pr_number, purpose="candidate", base_branch=args.base_branch, actors=actors)
    candidate = pr.get("head", {}).get("sha")
    if candidate != args.expected_head:
        raise LifecycleError("candidate PR head changed; refusing stale promotion")
    if pr.get("base", {}).get("sha") != args.expected_base:
        raise LifecycleError("verification base changed; refresh candidate before promotion")
    main_ref = _remote_ref(remote, args.main_ref)
    verification_ref = _remote_ref(remote, args.base_branch)
    if not main_ref or not verification_ref or verification_ref != args.expected_base:
        raise LifecycleError("main/verification refs could not be freshly re-read or verification moved")
    repo = Path(args.repository).resolve()
    fetch = subprocess.run([
        "git", "-C", str(repo), "fetch", args.git_remote,
        f"+refs/heads/{args.main_ref}:refs/lifecycle/main",
        f"+refs/heads/{args.base_branch}:refs/lifecycle/verification",
        f"+refs/pull/{args.pr_number}/head:refs/lifecycle/candidate",
    ], text=True, capture_output=True)
    if fetch.returncode:
        raise LifecycleError("failed to refresh immutable main, verification, and candidate refs before promotion")
    if _git(repo, "rev-parse", "refs/lifecycle/main") != main_ref or _git(repo, "rev-parse", "refs/lifecycle/verification") != verification_ref or _git(repo, "rev-parse", "refs/lifecycle/candidate") != candidate:
        raise LifecycleError("GitHub refs changed while promotion state was being refreshed")
    if not _is_ancestor(repo, main_ref, verification_ref):
        raise LifecycleError("verification branch does not contain current main release")
    evidence = _read_json(args.evidence)
    current = _read_json(args.current_state)
    current.update({
        "source_revision": main_ref,
        "oracle_revision": main_ref,
        "candidate_head": candidate,
        "expected_head": args.expected_head,
        "verification_contains_release": True,
        "required_review": False,
    })
    current_locks = {}
    lock_paths = _git(repo, "ls-tree", "-r", "--name-only", candidate).splitlines()
    candidate_lock_paths = sorted(name for name in lock_paths if CANDIDATE_LOCK.fullmatch(name))
    for name in candidate_lock_paths:
        content = subprocess.run(["git", "-C", str(repo), "show", f"{candidate}:{name}"], capture_output=True)
        match = re.fullmatch(r"pylock\.verify-candidate-(.+)\.toml", name)
        if content.returncode == 0 and match:
            current_locks[match.group(1)] = hashlib.sha256(content.stdout).hexdigest()
    reference = subprocess.run(["git", "-C", str(repo), "show", f"{candidate}:pylock.verify.toml"], capture_output=True)
    if reference.returncode:
        raise LifecycleError("candidate PR is missing the reference lock")
    if "3.12" not in current_locks or len(current_locks) < 2:
        raise LifecycleError("candidate PR does not contain Python 3.12 and newest interpreter locks")
    current["lock_digests"] = current_locks
    current["scope"] = "full"
    run_id = evidence.get("run_id")
    run_attempt = evidence.get("run_attempt")
    if not run_id or not isinstance(run_attempt, int):
        raise LifecycleError("evidence has no exact workflow run/attempt identity")
    run = _github_request(remote, f"actions/runs/{run_id}")
    if (run.get("repository", {}).get("full_name") != remote
            or str(run.get("run_attempt")) != str(run_attempt)
            or run.get("head_sha") != evidence.get("head_sha")
            or str(run.get("workflow_id")) != str(evidence.get("workflow_id"))
            or evidence.get("repository") != remote
            or evidence.get("purpose") != "candidate"):
        raise LifecycleError("evidence workflow/run/attempt/head/repository/purpose identity does not match GitHub")
    if run.get("conclusion") != "success":
        raise LifecycleError("required evidence workflow run did not conclude successfully")
    workflow_id = str(evidence.get("workflow_id"))
    if not _successful_aggregate_check(remote, "candidate", evidence["head_sha"], run, workflow_id):
        raise LifecycleError("evidence run has no matching trusted aggregate check on its exact original head")
    final_run = _github_request(remote, f"actions/runs/{args.final_head_run_id}")
    if (str(final_run.get("id")) != str(args.final_head_run_id)
            or str(final_run.get("workflow_id")) != workflow_id
            or str(final_run.get("run_attempt")) != str(args.final_head_run_attempt)
            or final_run.get("head_sha") != candidate or final_run.get("conclusion") != "success"
            or not _successful_aggregate_check(remote, "candidate", candidate, final_run, workflow_id)):
        raise LifecycleError("final candidate head lacks a matching successful aggregate workflow run")
    evidence["final_head_check_completed"] = True
    evidence["final_head_run_id"] = str(args.final_head_run_id)
    evidence["final_head_run_attempt"] = args.final_head_run_attempt
    reviews = _github_paginated(remote, f"pulls/{args.pr_number}/reviews")
    reviewers = set(args.required_reviewer or [])
    valid_review = _latest_approved_review(reviews, reviewers, {candidate})
    if not reviewers or not valid_review:
        raise LifecycleError("required owner approval on the current proposal is missing from candidate PR")
    current["required_review"] = True
    eligible, reason = promotion_eligible(evidence, current)
    if not eligible:
        raise LifecycleError(f"promotion refused: {reason}")
    # The API accepts an expected candidate head SHA, but cannot atomically
    # compare main with the candidate merge; explicitly retain this race.
    validate_diff("candidate", verification_ref, candidate, main_ref, repository=repo)
    latest_pr = _remote_pr(remote, args.pr_number, purpose="candidate", base_branch=args.base_branch, actors=actors)
    latest_main = _remote_ref(remote, args.main_ref)
    latest_verification = _remote_ref(remote, args.base_branch)
    if latest_pr.get("head", {}).get("sha") != candidate or latest_main != main_ref or latest_verification != verification_ref:
        raise LifecycleError("main, verification, or candidate advanced during promotion recheck")
    merged = _github_request(remote, f"pulls/{args.pr_number}/merge", method="PUT",
                             payload={"sha": candidate, "merge_method": "merge"})
    if merged.get("merged") is not True:
        raise LifecycleError("GitHub did not merge candidate at the expected head SHA")
    result = {"eligible": True, "merged": True, "expected_head_sha": candidate, "main_sha_rechecked": main_ref,
              "verification_sha": verification_ref, "checked_at": datetime.now(timezone.utc).isoformat(),
              "cross_ref_race": "main may advance after this precheck; GitHub's expected-head merge does not atomically guard main"}
    if args.output:
        _write_json(args.output, result)
    return result

def _cmd_finding(args: argparse.Namespace) -> dict:
    repo = Path(args.repository).resolve()
    head = _git(repo, "rev-parse", "HEAD")
    if head != args.expected_head:
        raise LifecycleError("finding state changed; refusing stale mutation")
    target = args.remote_repository or finding.get("repository")
    if not target or finding.get("repository") != target or finding.get("base_branch") != args.base_branch:
        raise LifecycleError("finding repository/base does not match explicit selection")
    result = _remote_finding_upsert(args, finding, head) if args.remote_repository else {
        "action": "prepared", "finding_id": finding.get("finding_id"), "evidence_refs": finding.get("evidence_refs", []),
        "head_sha": head, "repository": target, "base_branch": args.base_branch,
    }
    if args.output:
        _write_json(args.output, result)
    return result

def _cmd_prepare(args: argparse.Namespace) -> dict:
    return prepare_verification(
        args.purpose, args.source_revision, args.verification_revision, args.control_revision,
        args.run_id, args.run_attempt, args.output, repository=args.repository, base_branch=args.base_branch,
        workflow_id=args.workflow_id,
        oracle_revision=args.oracle_revision, newest_python=args.newest_python, evidence_input=args.evidence_input,
        proposal_inputs=args.proposal_inputs,
        boundary_manifest=args.boundary_manifest, lock_source=args.lock_source, source_handoff=args.source_handoff,
        verification_path=args.verification_path, batch_size=args.batch_size,
    )


def _attach_aggregate_evidence(descriptor: dict, results_document: dict, result: dict,
                              artifacts: Sequence[dict] = ()) -> None:
    jobs = results_document.get("results", {})
    bundles = {}
    evidence_refs = []
    artifact_by_name = {artifact.get("name"): artifact for artifact in artifacts if isinstance(artifact, dict)}
    for job_name in descriptor["required_jobs"]:
        job_result = jobs.get(job_name)
        if not isinstance(job_result, dict):
            continue
        bundle = job_result.get("bundle", job_result)
        if not isinstance(bundle, dict):
            continue
        artifact_name = job_result.get("artifact_name", bundle.get("artifact_name"))
        artifact = artifact_by_name.get(artifact_name) if artifact_name else None
        artifact_url = None
        if artifact:
            if artifact.get("expired"):
                result["failures"].append({"job": job_name, "reason": "required evidence artifact has expired"})
                result["conclusion"] = "failure"
            else:
                artifact_url = artifact.get("archive_download_url") or artifact.get("url")
        if job_result.get("artifact_url"):
            artifact_url = job_result["artifact_url"]
        refs = job_result.get("evidence_refs", [])
        if isinstance(refs, list):
            evidence_refs.extend(ref for ref in refs if isinstance(ref, str))
        if artifact_url:
            evidence_refs.append(artifact_url)
        bundles[job_name] = {
            "result_id": bundle.get("result_id"),
            "stack_hash": bundle.get("stack_hash"),
            "artifact_name": artifact_name,
            "artifact_url": artifact_url,
        }
    if descriptor.get("purpose") == "candidate" and not descriptor.get("proposal_id"):
        result["failures"].append({"reason": "candidate descriptor lacks immutable proposal identity"})
        result["conclusion"] = "failure"
    evidence_refs = sorted(set(evidence_refs))
    identity = {
        "repository": descriptor["repository"], "purpose": descriptor["purpose"],
        "run_id": str(descriptor["run_id"]), "run_attempt": descriptor["run_attempt"],
        "head_sha": result["head_sha"], "workflow_id": str(descriptor["workflow_id"]),
        "job_result_ids": {name: bundles[name]["result_id"] for name in sorted(bundles)},
    }
    primary_job = "candidate-3.12" if descriptor["purpose"] == "candidate" else "sync-3.12"
    primary = bundles.get(primary_job, {})
    result.update({
        "proposal_id": descriptor.get("proposal_id"),
        "source_revision": descriptor.get("proposal_inputs", {}).get("source_revision", descriptor.get("source_revision")),
        "oracle_revision": descriptor.get("proposal_inputs", {}).get("oracle_revision", descriptor.get("oracle_revision")),
        "lock_digests": descriptor.get("lock_digests", {}),
        "required_execution_complete": result["conclusion"] == "success",
        "stack_hash": primary.get("stack_hash"),
        "result_id": hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
        "artifact_url": evidence_refs[0] if evidence_refs else None,
        "evidence_refs": evidence_refs,
        "job_bundles": bundles,
    })

def _cmd_aggregate(args: argparse.Namespace) -> dict:
    descriptor = _read_json(args.descriptor)
    if not isinstance(descriptor, dict) or descriptor.get("schema_version") != 1:
        raise LifecycleError("trusted verification descriptor must be schema version 1")
    descriptor_identity = (descriptor.get("purpose"), descriptor.get("repository"), str(descriptor.get("run_id")),
                           descriptor.get("run_attempt"), descriptor.get("verification_revision"),
                           str(descriptor.get("workflow_id")))
    invocation_identity = (args.purpose, args.repository, str(args.run_id), args.run_attempt, args.head_sha,
                           str(args.workflow_id))
    if descriptor_identity != invocation_identity:
        raise LifecycleError("trusted descriptor purpose/repository/workflow/run/attempt/head identity does not match aggregation")
    required_results = _read_json(args.required_results)
    result = aggregate_verification(
        args.purpose, required_results, repository=args.repository, workflow_id=args.workflow_id,
        run_id=args.run_id, run_attempt=args.run_attempt, head_sha=args.head_sha,
        required_jobs=descriptor.get("required_jobs"),
    )
    artifacts = []
    if args.remote_repository:
        run = _github_request(args.remote_repository, f"actions/runs/{args.run_id}")
        if (run.get("repository", {}).get("full_name") != args.remote_repository
                or str(run.get("workflow_id")) != str(args.workflow_id)
                or str(run.get("run_attempt")) != str(args.run_attempt)
                or run.get("head_sha") != args.head_sha):
            raise LifecycleError("GitHub run identity does not match aggregate descriptor")
        page = 1
        while True:
            response = _github_request(args.remote_repository, f"actions/runs/{args.run_id}/artifacts?per_page=100&page={page}")
            artifacts.extend(response.get("artifacts", []))
            if len(artifacts) >= response.get("total_count", 0) or not response.get("artifacts"):
                break
            page += 1
    _attach_aggregate_evidence(descriptor, required_results, result, artifacts)
    if args.remote_repository and args.purpose != "ledger":
        for job, bundle in result["job_bundles"].items():
            if not bundle.get("artifact_url"):
                result["failures"].append({"job": job, "reason": "required evidence artifact URL is missing from this run"})
                result["conclusion"] = "failure"
        result["required_execution_complete"] = result["conclusion"] == "success"
    if args.remote_repository:
        check = _github_request(args.remote_repository, "check-runs", method="POST", payload={
            "name": "verification-purpose", "head_sha": args.head_sha, "status": "completed",
            "conclusion": result["conclusion"], "external_id": f"{args.purpose}:{args.run_id}:{args.run_attempt}:{args.head_sha}",
            "output": {"title": "Dependency verification", "summary": json.dumps(result, sort_keys=True)},
        })
        result["check_run_id"] = check.get("id")
    if args.output:
        _write_json(args.output, result)
    return result


def _common_remote(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--remote-repository", help="explicit GitHub owner/name slug; enables remote mutation")
    parser.add_argument("--git-remote", default="origin", help="configured Git remote used for branch pushes")
def _common_repo(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--repository", required=True, help="explicit local repository path")
    parser.add_argument("--base-branch", required=True, help="explicit protected base branch")


def _add_workflow_commands(sub) -> None:
    prepare = sub.add_parser("prepare-verification", help="write immutable descriptors for trusted lanes and boundary batches")
    prepare.add_argument("--purpose", required=True, choices=("candidate", "sync", "ledger"))
    prepare.add_argument("--source-revision", required=True)
    prepare.add_argument("--verification-revision", required=True)
    prepare.add_argument("--control-revision", required=True)
    prepare.add_argument("--workflow-id", required=True, help="numeric GitHub Actions workflow ID")
    prepare.add_argument("--oracle-revision")
    prepare.add_argument("--run-id", required=True)
    prepare.add_argument("--run-attempt", required=True, type=int)
    prepare.add_argument("--repository", required=True)
    prepare.add_argument("--base-branch", required=True)
    prepare.add_argument("--newest-python", default="3.14")
    prepare.add_argument("--evidence-input")
    prepare.add_argument("--boundary-manifest")
    prepare.add_argument("--proposal-inputs", help="immutable candidate proposal identity inputs JSON")
    prepare.add_argument("--lock-source")
    prepare.add_argument("--source-handoff")
    prepare.add_argument("--verification-path")
    prepare.add_argument("--batch-size", type=int, default=50)
    prepare.add_argument("--output", required=True)
    prepare.set_defaults(handler=_cmd_prepare)

    aggregate = sub.add_parser("aggregate-verification", help="fail closed when required result artifacts are missing or stale")
    aggregate.add_argument("--purpose", required=True, choices=("candidate", "sync", "ledger"))
    aggregate.add_argument("--required-results", required=True)
    aggregate.add_argument("--descriptor", required=True, help="trusted immutable verification-descriptor.json")
    aggregate.add_argument("--repository", required=True)
    aggregate.add_argument("--workflow-id", required=True)
    aggregate.add_argument("--run-id", required=True)
    aggregate.add_argument("--run-attempt", required=True, type=int)
    aggregate.add_argument("--head-sha", required=True)
    aggregate.add_argument("--remote-repository")
    aggregate.add_argument("--output")
    aggregate.set_defaults(handler=_cmd_aggregate)



def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    _add_workflow_commands(sub)

    discover = sub.add_parser("discover", help="identify whether immutable inputs merit a candidate proposal")
    _common_remote(discover)
    _common_repo(discover)
    discover.add_argument("--expected-head", required=True)
    discover.add_argument("--inputs", required=True)
    discover.add_argument("--ledger")
    discover.add_argument("--closed-prs")
    discover.add_argument("--reconsider", action="store_true")
    discover.add_argument("--candidate-branch", default="bot/dependency-candidate")
    discover.add_argument("--expected-candidate-head")
    discover.add_argument("--proposal-tree")
    discover.add_argument("--required-reviewer", action="append", default=[])
    discover.add_argument("--finalize-evidence")
    discover.add_argument("--owner-review")
    discover.add_argument("--pr-number", type=int)
    discover.add_argument("--allowed-actor", action="append", default=[])
    discover.add_argument("--output")
    discover.set_defaults(handler=_cmd_discover)

    sync = sub.add_parser("sync", help="create/update a local sync head from verification and an exact release SHA")
    _common_repo(sync)
    _common_remote(sync)
    sync.add_argument("--expected-base", required=True)
    sync.add_argument("--source-revision", required=True)
    sync.add_argument("--branch", default="bot/verification-sync")
    sync.add_argument("--lock-tree")
    sync.add_argument("--bootstrap", action="store_true")
    sync.add_argument("--pr-number", type=int)
    sync.add_argument("--expected-sync-head")
    sync.add_argument("--allowed-actor", action="append", default=[])
    sync.add_argument("--merge-if-green", action="store_true")
    sync.add_argument("--main-ref", default="main")
    sync.add_argument("--workflow-id")
    sync.add_argument("--verification-run-id")
    sync.add_argument("--run-attempt", type=int)
    sync.set_defaults(handler=_cmd_sync)

    record = sub.add_parser("record", help="append validated decisions to the rolling ledger branch")
    _common_repo(record)
    _common_remote(record)
    record.add_argument("--expected-head", required=True)
    record.add_argument("--expected-base", required=True)
    record.add_argument("--branch", default="bot/verification-ledger")
    record.add_argument("--entries")
    record.add_argument("--closed-pr-number", type=int)
    record.add_argument("--decision", choices=("finding_dispositioned", "boundary_moved"))
    record.add_argument("--issue-number", type=int)
    record.add_argument("--review-comment-id", type=int)
    record.add_argument("--evidence")
    record.add_argument("--allowed-actor", action="append", default=[])
    record.add_argument("--required-reviewer", action="append", default=[])
    record.add_argument("--evidence-output")
    record.set_defaults(handler=_cmd_record)

    check = sub.add_parser("check-pr", help="validate trusted PR metadata and its purpose-specific tree delta")
    _common_repo(check)
    _common_remote(check)
    check.add_argument("--purpose", required=True, choices=("candidate", "ledger", "sync"))
    check.add_argument("--pr-data")
    check.add_argument("--pr-number", type=int)
    check.add_argument("--allowed-actor", action="append", required=True)
    check.add_argument("--expected-head")
    check.add_argument("--expected-base")
    check.add_argument("--source-revision")
    check.set_defaults(handler=_cmd_check_pr)

    promote = sub.add_parser("promote", help="recheck freshness and emit expected-head merge authorization; never auto-merges")
    _common_repo(promote)
    _common_remote(promote)
    promote.add_argument("--expected-head", required=True)
    promote.add_argument("--expected-base", required=True)
    promote.add_argument("--main-ref", required=True)
    promote.add_argument("--current-state", required=True)
    promote.add_argument("--evidence", required=True)
    promote.add_argument("--final-head-run-id", required=True)
    promote.add_argument("--final-head-run-attempt", required=True, type=int)
    promote.add_argument("--pr-number", required=True, type=int)
    promote.add_argument("--allowed-actor", action="append", required=True)
    promote.add_argument("--required-reviewer", action="append", required=True)
    promote.add_argument("--output")
    promote.set_defaults(handler=_cmd_promote)

    finding = sub.add_parser("finding", help="prepare a validated finding issue upsert for a trusted caller")
    _common_repo(finding)
    _common_remote(finding)
    finding.add_argument("--expected-head", required=True)
    finding.add_argument("--finding-data", required=True)
    finding.add_argument("--allowed-actor", action="append", required=True)
    finding.add_argument("--output")
    finding.set_defaults(handler=_cmd_finding)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        result = args.handler(args)
    except (LifecycleError, OSError, subprocess.SubprocessError) as exc:
        print(f"lifecycle refused: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    if args.command == "aggregate-verification" and result.get("conclusion") != "success":
        return 1
    if args.command == "record" and result.get("recorded") is not True:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
