"""Disposable end-to-end lifecycle smoke; run manually, never as a project test.

Usage: python scripts/verification/lifecycle_smoke.py
Uses temporary local repositories plus a loopback GitHub API stub for concurrent ledger appends.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.verification.lifecycle import proposal_id  # noqa: E402


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def run_cli(*args: str, env: dict | None = None, check: bool = True) -> subprocess.CompletedProcess:
    merged = os.environ.copy()
    merged["PYTHONPATH"] = str(ROOT) + os.pathsep + merged.get("PYTHONPATH", "")
    if env:
        merged.update(env)
    command = [sys.executable, "-m", "scripts.verification.lifecycle", *args]
    try:
        return subprocess.run(command, cwd=ROOT, env=merged, capture_output=True, text=True, check=check)
    except subprocess.CalledProcessError as exc:
        raise AssertionError(f"CLI failed ({exc.returncode}): {command!r}\nstdout:\n{exc.stdout}\nstderr:\n{exc.stderr}") from exc


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, sort_keys=True) + "\n", encoding="utf-8")


def init(repo: Path, branch: str = "verification") -> None:
    repo.mkdir(parents=True)
    git(repo, "init", "-b", branch)
    git(repo, "config", "user.email", "bot@example.invalid")
    git(repo, "config", "user.name", "Verification Bot")


def commit(repo: Path, message: str) -> str:
    git(repo, "add", "--all")
    git(repo, "commit", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def entry(result_id: str) -> dict:
    return {
        "decision": "finding_dispositioned", "stack_hash": None, "lane": "reference",
        "source_revision": "a" * 40, "oracle_revision": "b" * 40,
        "lock_digests": {"3.12": "c" * 64}, "proposal_id": "d" * 64,
        "result_id": result_id, "run_id": "run-1", "run_attempt": 1,
        "artifact_url": None, "evidence_refs": ["artifact://evidence"],
        "decided_by": "owner", "date": "2026-09-30", "reason": "reviewed disposition",
    }


class GitHubStub(BaseHTTPRequestHandler):
    bare: Path
    next_pr = 100
    lock = threading.Lock()

    open_pulls: list[dict] = []
    created_pulls = 0
    applied_labels = 0

    def _send(self, code: int, value: object) -> None:
        data = json.dumps(value).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        path = unquote(urlsplit(self.path).path)
        marker = "/git/ref/heads/"
        if marker in path:
            branch = path.split(marker, 1)[1]
            ref = f"refs/heads/{branch}"
            result = subprocess.run(["git", "--git-dir", str(self.bare), "rev-parse", "--verify", ref],
                                    capture_output=True, text=True)
            if result.returncode:
                self._send(404, {"message": "Not Found"})
            else:
                self._send(200, {"ref": ref, "object": {"sha": result.stdout.strip()}})
        elif path.endswith("/pulls"):
            query = parse_qs(urlsplit(self.path).query)
            base_ref, head_filter = query.get("base", [""])[0], query.get("head", [""])[0]
            with self.lock:
                selected = [dict(pr) for pr in self.open_pulls
                            if pr["base"]["ref"] == base_ref and f"owner:{pr['head']['ref']}" == head_filter]
            self._send(200, selected)
        else:
            self._send(404, {"message": "Not Found"})

    def do_POST(self) -> None:
        path = unquote(urlsplit(self.path).path)
        size = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(size) or b"{}")
        if path.endswith("/pulls"):
            with self.lock:
                duplicate = next((pr for pr in self.open_pulls
                                  if pr["base"]["ref"] == body["base"] and pr["head"]["ref"] == body["head"]), None)
                if duplicate:
                    self._send(422, {"message": "A pull request already exists"})
                    return
                type(self).next_pr += 1
                number = type(self).next_pr
                ref = f"refs/heads/{body['head']}"
                head_sha = subprocess.run(["git", "--git-dir", str(self.bare), "rev-parse", "--verify", ref],
                                          check=True, capture_output=True, text=True).stdout.strip()
                pr = {"number": number, "state": "open", "html_url": f"https://example.invalid/pull/{number}",
                      "body": body.get("body", ""), "user": {"login": "verification-bot"},
                      "base": {"repo": {"full_name": "owner/repo"}, "ref": body["base"]},
                      "head": {"repo": {"full_name": "owner/repo"}, "ref": body["head"], "sha": head_sha},
                      "labels": []}
                self.open_pulls.append(pr)
                type(self).created_pulls += 1
            self._send(201, pr)
        elif "/issues/" in path and path.endswith("/labels"):
            number = int(path.split("/issues/", 1)[1].split("/", 1)[0])
            with self.lock:
                pr = next(item for item in self.open_pulls if item["number"] == number)
                pr["labels"] = [{"name": label} for label in body.get("labels", [])]
                type(self).applied_labels += 1
            self._send(200, pr["labels"])
    def do_PATCH(self) -> None:
        path = unquote(urlsplit(self.path).path)
        size = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(size) or b"{}")
        number = int(path.rsplit("/", 1)[1])
        with self.lock:
            pr = next(item for item in self.open_pulls if item["number"] == number)
            pr.update(body)
            self._send(200, pr)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="verification-lifecycle-smoke-") as temporary:
        root = Path(temporary)

        candidate = root / "candidate"
        init(candidate)
        for name in ("pylock.verify.toml", "pylock.verify-minimum.toml",
                     "pylock.verify-candidate-3.12.toml", "pylock.verify-candidate-3.14.toml"):
            (candidate / name).write_text("packages = []\n", encoding="utf-8")
        base = commit(candidate, "verification base")
        for name in ("pylock.verify.toml", "pylock.verify-candidate-3.12.toml", "pylock.verify-candidate-3.14.toml"):
            (candidate / name).write_text("packages = []\n# proposed selection\n", encoding="utf-8")
        candidate_head = commit(candidate, "candidate locks")
        trust = root / "candidate-pr.json"
        write_json(trust, {"repository": str(candidate), "base": "verification", "purpose": "candidate",
                           "actor": "bot", "base_sha": base, "head_sha": candidate_head})
        args = ("check-pr", "--repository", str(candidate), "--base-branch", "verification",
                "--purpose", "candidate", "--pr-data", str(trust), "--allowed-actor", "bot")
        run_cli(*args)
        refused = run_cli(*args, "--expected-head", "f" * 40, check=False)
        assert refused.returncode != 0 and "expected head" in refused.stderr
        (candidate / "unexpected.txt").write_text("not an approved candidate path\n", encoding="utf-8")
        bad_head = commit(candidate, "unexpected candidate file")
        write_json(trust, {"repository": str(candidate), "base": "verification", "purpose": "candidate",
                           "actor": "bot", "base_sha": base, "head_sha": bad_head})
        refused = run_cli(*args, check=False)
        assert refused.returncode != 0 and "unapproved path" in refused.stderr

        # Sync allowlist admits the exact released commit plus one explicit empty-ledger bootstrap.
        sync_repo = root / "sync"
        init(sync_repo)
        (sync_repo / "README.txt").write_text("verification branch\n", encoding="utf-8")
        sync_base = commit(sync_repo, "verification base without locks or ledger")
        git(sync_repo, "switch", "-c", "main")
        (sync_repo / ".github/workflows").mkdir(parents=True)
        (sync_repo / ".github/workflows/release.yml").write_text("name: release\n", encoding="utf-8")
        source = commit(sync_repo, "released workflow")
        git(sync_repo, "switch", "verification")
        run_cli("sync", "--repository", str(sync_repo), "--base-branch", "verification",
                "--expected-base", sync_base, "--source-revision", source, "--branch", "bot/sync-smoke", "--bootstrap")
        sync_head = git(sync_repo, "rev-parse", "bot/sync-smoke")
        sync_pr = root / "sync-pr.json"
        write_json(sync_pr, {"repository": str(sync_repo), "base": "verification", "purpose": "sync",
                             "actor": "bot", "base_sha": sync_base, "head_sha": sync_head,
                             "source_revision": source})
        run_cli("check-pr", "--repository", str(sync_repo), "--base-branch", "verification",
                "--purpose", "sync", "--pr-data", str(sync_pr), "--allowed-actor", "bot",
                "--source-revision", source)
        assert (sync_repo / "verification/ledger.jsonl").read_bytes() == b""

        # Ledger path allowlist plus genuinely concurrent append-only writers against a bare Git remote.
        ledger = root / "ledger"
        init(ledger)
        (ledger / "verification").mkdir()
        (ledger / "verification/ledger.jsonl").write_text(json.dumps(entry("seed"), sort_keys=True) + "\n")
        ledger_base = commit(ledger, "initial ledger")
        git(ledger, "branch", "bot/verification-ledger")
        bare = root / "remote.git"
        subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
        git(ledger, "remote", "add", "origin", str(bare))
        git(ledger, "push", "origin", "verification", "bot/verification-ledger")
        clones = []
        for index in range(2):
            clone = root / f"writer-{index}"
            subprocess.run(["git", "clone", str(bare), str(clone)], check=True, capture_output=True)
            git(clone, "config", "user.email", "bot@example.invalid")
            git(clone, "config", "user.name", "Verification Bot")
            clones.append(clone)

        GitHubStub.bare = bare
        server = ThreadingHTTPServer(("127.0.0.1", 0), GitHubStub)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        api_env = {"GH_TOKEN": "disposable-smoke-token", "GITHUB_API_URL": f"http://127.0.0.1:{server.server_port}"}
        entry_files = []
        processes = []
        for index, clone in enumerate(clones):
            entry_path = root / f"entry-{index}.jsonl"
            entry_path.write_text(json.dumps(entry(f"parallel-{index}"), sort_keys=True) + "\n")
            entry_files.append(entry_path)
            command = [sys.executable, "-m", "scripts.verification.lifecycle", "record",
                       "--repository", str(clone), "--base-branch", "verification", "--expected-head", ledger_base,
                       "--expected-base", ledger_base, "--branch", "bot/verification-ledger", "--entries", str(entry_path),
                       "--remote-repository", "owner/repo", "--allowed-actor", "verification-bot"]
            environment = os.environ.copy()
            environment.update(api_env)
            environment["PYTHONPATH"] = str(ROOT) + os.pathsep + environment.get("PYTHONPATH", "")
            processes.append(subprocess.Popen(command, cwd=ROOT, env=environment, stdout=subprocess.PIPE,
                                              stderr=subprocess.PIPE, text=True))
        outcomes = [process.communicate(timeout=60) + (process.returncode,) for process in processes]
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        assert all(code == 0 for _stdout, _stderr, code in outcomes), outcomes
        responses = [json.loads(stdout) for stdout, _stderr, _code in outcomes]
        assert all(response.get("recorded") is True for response in responses)
        assert GitHubStub.created_pulls >= 1 and GitHubStub.applied_labels == GitHubStub.created_pulls
        ledger_head = subprocess.run(["git", "--git-dir", str(bare), "rev-parse", "refs/heads/bot/verification-ledger"],
                                     check=True, capture_output=True, text=True).stdout.strip()
        git(clones[0], "fetch", "origin", "+refs/heads/bot/verification-ledger:refs/lifecycle/final-ledger")
        ledger_bytes = subprocess.run(["git", "--git-dir", str(bare), "show", f"{ledger_head}:verification/ledger.jsonl"],
                                      check=True, capture_output=True).stdout
        assert all(f'"result_id": "parallel-{index}"'.encode() in ledger_bytes for index in range(2))
        ledger_pr = root / "ledger-pr.json"
        write_json(ledger_pr, {"repository": str(clones[0]), "base": "verification", "purpose": "ledger",
                               "actor": "bot", "base_sha": ledger_base, "head_sha": ledger_head})
        run_cli("check-pr", "--repository", str(clones[0]), "--base-branch", "verification",
                "--purpose", "ledger", "--pr-data", str(ledger_pr), "--allowed-actor", "bot")

        # Closed rejection dedup uses the real discovery CLI and captured proposal identity.
        candidate_inputs = {"source_revision": base, "oracle_revision": base, "interpreters": ["3.12", "3.14"],
                            "lock_selections": {"reference": "a" * 64, "candidate": "b" * 64}}
        identity = proposal_id(candidate_inputs)
        inputs_file, closed_file = root / "inputs.json", root / "closed.json"
        write_json(inputs_file, candidate_inputs)
        write_json(closed_file, [{"state": "closed", "purpose": "candidate", "proposal_id": identity,
                                  "merged": False, "labels": ["rejected: unchanged constraint"], "comments": []}])
        result = run_cli("discover", "--repository", str(candidate), "--base-branch", "verification",
                         "--expected-head", bad_head, "--inputs", str(inputs_file), "--closed-prs", str(closed_file))
        assert json.loads(result.stdout)["action"] == "summary"

        # Trusted descriptor, not artifact-provided job lists, defines aggregation gates.
        manifest, locks = root / "boundary.json", root / "locks.json"
        write_json(manifest, {"source_revision": base, "pairs": []})
        digest = "a" * 64
        write_json(locks, {
            "candidate:3.12": {"lock_path": "pylock.verify-candidate-3.12.toml", "env_name": "candidate312",
                               "blob_sha": "b" * 40, "original_digest": digest, "effective_digest": digest},
            "candidate:3.14": {"lock_path": "pylock.verify-candidate-3.14.toml", "env_name": "candidate314",
                               "blob_sha": "c" * 40, "original_digest": digest, "effective_digest": digest},
        })
        descriptor_dir = root / "descriptor"
        run_cli("prepare-verification", "--purpose", "candidate", "--source-revision", base,
                "--verification-revision", bad_head, "--control-revision", base, "--workflow-id", "42", "--run-id", "smoke-run",
                "--run-attempt", "1", "--repository", "owner/repo", "--base-branch", "verification",
                "--lock-source", str(locks), "--boundary-manifest", str(manifest),
                "--proposal-inputs", str(inputs_file),
                "--verification-path", str(candidate), "--output", str(descriptor_dir))
        descriptor = json.loads((descriptor_dir / "verification-descriptor.json").read_text())
        assert descriptor["required_jobs"] == ["candidate-3.12", "candidate-3.14"]
        assert descriptor["boundary"]["status"] == "accounted" and descriptor["boundary"]["runnable_pairs"] == 0
        results_path = root / "results.json"
        write_json(results_path, {"results": {}})
        agg_args = ("aggregate-verification", "--purpose", "candidate", "--descriptor",
                    str(descriptor_dir / "verification-descriptor.json"), "--required-results", str(results_path),
                    "--repository", "owner/repo", "--workflow-id", "42", "--run-id", "smoke-run",
                    "--run-attempt", "1", "--head-sha", bad_head)
        refused = run_cli(*agg_args, check=False)
        assert refused.returncode != 0 and json.loads(refused.stdout)["conclusion"] == "failure"
        expected = {"repository": "owner/repo", "workflow_id": "42", "run_id": "smoke-run",
                    "run_attempt": 1, "head_sha": bad_head, "purpose": "candidate",
                    "conclusion": "success", "complete": True}
        write_json(results_path, {"required_jobs": [],
                                  "results": {name: {**expected, "result_id": f"result-{name}", "stack_hash": None}
                                              for name in descriptor["required_jobs"]}})
        assert run_cli(*agg_args).returncode == 0

        print("PASS: candidate/ledger/sync allowlists, expected-head refusal, bootstrap, concurrent append retry, rejection dedup")


if __name__ == "__main__":
    main()
