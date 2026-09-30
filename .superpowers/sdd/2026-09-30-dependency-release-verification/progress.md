# SDD ledger — plan: /home/ubuntu/git/mountainash-io/mountainash-central/04.planning/mountainash/superpowers/plans/2026-09-30-dependency-release-verification.md

Authorization: user requested implementation, confirmed develop and a separate worktree.
Branch: feature/dependency-release-verification
Worktree: /home/ubuntu/git/mountainash-io/mountainash-dependency-release-verification
Base: 662ea119e9bcf7cf08e149e4e7c3b5563585e6a0
Central documents remain in the primary mountainash-central checkout.
No LSP configured. No static type checking authorized.
Task 8 requires separately authorized release and owner credential/protection configuration; no activation claimed.

## Exploratory spike checkpoint — owner decision

The owner stopped implementation and requested preservation on the feature branch as an exploratory spike. This supersedes the implementation-in-progress status below. Do not merge or activate these workflows.

- Preserve all implementation changes, including unfinished security repairs and draft workflows; no completion or end-to-end validation is claimed.
- The latest lock security, lifecycle, lane-runner and workflow edits have not been validated together. Workflow structure/contracts and promotion authorization still require review.
- Earlier passing focused tests and runtime probes describe their tested checkpoints, not the final archived tree.
- Full released-reference setup is blocked by released transport metadata naming `mountainash-utils-files`; private-source CI activation remains owner-deferred.
- No full suite, live workflow activation, promotion or PR has been completed. Resume only after an explicit scope decision.

## Preflight interface review

| Tasks | Producer and consumer | Finding |
|---|---|---|
| 1 / 2 | Frozen apply consumes narrowed PEP751 lock with unchanged effective-input metadata | Compatible; metadata must survive artifact narrowing. |
| 1 / 4 | Boundary uses reference-preferred resolver with exact coordinate constraints | Compatible; source pins are complete, no defeating declared requirements. |
| 1 / 5 | apply_lock returns interpreter; runner installs immutable root wheel separately | Compatible; root not implicitly installed by dep sync. |
| 1 / 6 | Canonical lock package/source/artifact identity versus byte digest | Compatible; proposal excludes serialization and timestamps, evidence retains byte digests. |
| 1 / 7 | Git-only acquisition exports verified token-free bundles | Compatible; never move credentialed cache/home to execution. |
| 2 / 4 | Captured complete environments reconcile proposed applicability | Compatible; actual engine values, not owning-package substitutes. |
| 2 / 5 | Artifact selection, capture, bundles and replay | Compatible; target child captures target environment, no controller imports. |
| 2 / 6 | Stack identity and attempt-specific result identity | Compatible; setup failure allows null stack. |
| 2 / 7 | Evidence artifacts with immutable bindings | Compatible; upload partial evidence, 90-day retention. |
| 3 / 5 | Unique loaded plugin, journal, finalize_events | Compatible; preserve pytest status, teardown precedence and partial journals. |
| 3 / 4 | Explicit canonical backend labels and legacy aliases | Compatible; unparametrized tests retained. |
| 4 / 5 | Complete boundary manifest and per-side descriptors | Compatible; unavailable discovery is accounted, not absence-as-pass. |
| 4 / 7 | Runnable pairs to bounded matrix batches | Compatible; empty matrix legitimate, no truncation. |
| 5 / 6 | Required execution evidence to purpose-specific eligibility | Compatible; no-pair/ordinary skips add no new gate. |
| 5 / 7 | Immutable descriptors and fresh execution jobs | Compatible; raw output is data, never shell code. |
| 6 / 7 | Trusted lifecycle CLI and purpose check | Compatible; fresh tokens only after execution. |
| 7 / 8 | Initial code PR precedes separately authorized workflow release | Compatible; local delivery does not claim activation. |
| 8 / 9 | Live proof receipts and actual status | Compatible; all acceptance retained, owner prerequisites explicit. |
| 1 / 9 | Config, tests, runtime receipt and final scoped validation | Compatible; no generated production locks on develop. |
| 2 / 9 | Replay receipts and final scoped validation | Compatible; retain provenance limits. |
| 3 / 9 | Plugin regressions and final validation | Compatible; existing pytest.ini untouched. |
| 4 / 9 | Inventory smoke and final validation | Compatible; no declaration repairs. |
| 5 / 9 | CLI smoke and final full reference lane | Compatible; actual failures reported. |
| 6 / 9 | Lifecycle smoke and review | Compatible; no unattended candidate merge. |
| 7 / 9 | Workflow validation and trust review | Compatible; existing workflows unchanged. |

## Task self-consistency

| Task | Check | Finding |
|---|---|---|
| 1 | Files, regressions, real resolver and frozen application | Consistent; local Hatch must meet >=1.18.1. |
| 2 | Selected artifact receipts, hash identity, replay | Consistent; no invented identity from all permitted wheels. |
| 3 | Subprocess tests, precedence, three selector fields | Consistent; strict XPASS and original exit retained. |
| 4 | Both catalogue namespaces, full matcher, accounted inventory | Consistent; no custom parser. |
| 5 | Stdlib outer process, child imports, root wheel installation | Consistent; source/control/oracle separated. |
| 6 | Pure policy and live mutation CLI | Consistent; owner promotion switch disabled by default. |
| 7 | Four workflows, acquisition/execution/mutation isolation | Consistent; purpose checks apply only to verification. |
| 8 | Release order, owner prerequisites, live proofs | Consistent; unavailable credentials do not block local implementation. |
| 9 | Cleanup after smoke, final review, central receipts | Consistent; initial PR after Task 7, final closure after live proof. |

Ruling: Execute disjoint lock and pure lifecycle slices concurrently with fixed plan schemas, while controller owns validation — task 6 does not consume task 1 implementation and direct harness policy favors genuine concurrency over the skill's serial default — costs integration rework if a schema needs correction.
Ruling: The unavailable using-git-worktrees skill is replaced by explicit git worktree creation from the user-confirmed develop branch — required skill is not installed and the branch/worktree operation succeeded — costs no behavioral change; setup is recorded here.
Ruling: Run targeted red/green commands in the controller, not concurrent workers — direct harness policy prohibits concurrent-worker validation — costs additional test-first handoff but avoids validation against partial sibling edits.

## Execution
Tasks 1–9 pending. No behavioral proof yet.

Ruling: Start Task3 and Task4 while lock implementation proceeds, because their public matcher/plugin contracts are already fixed and they do not consume lock implementation — preserves real disjoint concurrency without widening scope — costs integration adjustment if runner-facing representations need refinement.

Task 1 red: existing full test interpreter plus worktree PYTHONPATH, `pytest -q tests/scripts/test_verification_locks.py`, exit 2: new scripts.verification package absent.
Task 6 red: same interpreter, `pytest -q tests/scripts/test_verification_lifecycle.py`, exit 2: new scripts.verification package absent.
Ordinary worktree Hatch test setup failed resolving mountainash-transport 0.1.0's auth-client >=0.1,<0.2 against current sibling checkout. Runtime requirements remain unchanged; focused development checks use existing interpreter with worktree source. Full frozen verification remains separately required.
Tooling provisioned at /tmp/ma235-tools: Hatch 1.18.1, uv, pytest 8.3.5, pytest-timeout, packaging 26.3, PyYAML; Python 3.12.14.
Workers: LockLifecycle (Task1), ProposalLifecycle (Task6), OutcomeClassification (Task3), BoundaryWitnesses (Task4). No commits or green proof yet.

Task 2 (controller-owned) red: missing scripts.verification.evidence module; initial identity/partial-bundle regressions green: 3 passed, command existing test Python -m pytest -q tests/scripts/test_verification_evidence.py. Artifact selection/replay smoke still pending lock helper integration.
Task 4 red: missing boundaries module; BoundaryWitnesses authorized implementation.
Task 3 first red exposed missing pytester fixture (test defect, corrected); next red exercised missing plugin/journal and absent finalize_events implementation. Residual undefined test variable and stale class spelling sent to worker. OutcomeClassification authorized implementation; parent will run green.

Owner decision: private-source CI activation deferred. Public-only source visibility gate is authorized; private/unknown sources fail before upload. No private bundles in public Actions artifacts. This does not defer local Tasks1–7 or authorize release/App changes.
Task4 targeted green: 17 passed; actual inventory CLI and /tmp/ma235-boundary-smoke.py emitted INVENTORY_ACCOUNTING_PASSED, equal discovered/accounted identity sets including information and policy. Commit3abb93b7 contains only Task4 script/tests; adversarial review pending.
Task3 integrated green exposed actual misclassification and missing exception frames; sent failures and real journals to OutcomeClassification. No completion claimed.
Task6 baseline fixture corrected, remaining stale-head test uses unchanged value; sent to owner. No completion claimed.
Task1 runtime smoke exposed self-template rejection and parsing PEP751 as requirements text; repairs underway. No frozen/minimum proof claimed yet.
Task2 wheel-only direct-uv smoke passed, but final Hatch replay currently blocked by Task1 self-template handling; full replay proof pending.
Task5 missing CLI red observed exit1; LaneIntegration authorized full implementation. Task7 authoring against fixed CLI contracts with ProposalLifecycle, no remote mutations.
Ruling: Finalize runner/workflow contracts concurrently with module writers, sharing ownership through named agents — the missing pieces are concrete interfaces, not dependency implementations — costs integrated rework, checked by real CLI/YAML proofs before delivery.

Task3 green: 13 subprocess regressions passed (8.78s), including strict XPASS, optional/required skips, timeout, import failures, teardown, selector aliases and partial process exit. Commitbabcd526; independent OutcomeReview pending.
Task6 green checkpoint: 16 focused tests passed, commitadecc5dc. Aggregate empty/null result and batch schema defects remain assigned; actual CLI smoke and LifecycleSecurityReview pending.
Task4 adversarial reviews found eligible-path undefined names, missing DuckDB provider acquisition, lost discovery exclusions/contributing regions, incorrect required-observation classification and missing actual requested-coordinate comparison; repairs assigned. Initial green did not exercise these paths; no completion claimed.
Wheel proof: uv build --wheel produced mountainash-0.1.0; installed --no-deps into disposable venv and read importlib.metadata. Project metadata exactly equals seed662ea119, Requires-Python remains >=3.12, no pytest/Hatch/Git pins in Requires-Dist. Artifact770 records output.
Actionlint1.7.12 official Linuxarm64 binary provisioned in /tmp/ma235-tools after verifying releaseasset SHA256325e971b6ba9bfa504672e29be93c24981eeb1c07576d730e9f7c8805afff0c6. Workflow validation waits for stable files.
Full-reference prerequisite: previous sibling defaults were worker-local HEADs, not parent-observed releasedmain. Parent resolved immutable official main heads once: files4ebb0e821a52badaf3285423ab30b2d94569e6e5; transportb4c19d0f253f270197a25988ca5e985e7d6deb75; settings7806eb8461daa89d111514dc103cbc92ddf6e375; auth-clientdc9c6c38aa61dd694f11a076e5e0be8453c615c3. Requested Task1 initialdefaults use these grounded heads.

Task2 final frozen smoke PASSED: /tmp/ma235-evidence-smoke.py, 2.39s, selected retained artifact SHA112266ba7282be99fe7baadaf9633eb730be986cc162865caf1a0799365e289b, actual Hatch install/replay canonical stack bothbc4ecc94f67226876e61f69d966450a785bc941eee06ae49cb32e99bc345fa97. Three focused tests passed; commit44f76464. EvidenceReview pending.
Task1 five regressions now pass: stale-input rejection, credential URL rejection and actual lowest-direct under UV_CONSTRAINT/UV_OVERRIDE. Full smoke reached candidate after successful minimum/reference; candidate filename exposed PEP751 invalid dot requirement.
Ruling: Use actual lower-level Hatch locker API with complete Hatch-expanded requirements, not `hatch env lock` CLI — observed CLI invokes prepare_environment and installs root before resolution, violating staged execution — costs reliance on Hatch locker API, exercised with installed1.18.1.
Ruling: Scratch frozen-apply config sets skip-install=true ONLY after original effective-input verification — installed Hatch virtual.py261–265 otherwise installs root with a resolver before applying lock — root source wheel remains separately installed --no-deps by runner.
Ruling: Candidate PEP751 filenames use Python3-12/3-14 encoding, while interpreter coordinates remain3.12/3.14 — actual uv compile AND sync reject dots inside pylock.<name>.toml — migrate every config/workflow/lifecycle caller and update approved example in final receipt.
Task3 post-review14 focused tests passed9.68s; commitd9833fff. OutcomeReview confirmed all3 findings resolved. Redundant fake-event test removed because real subprocess imports/timeouts already defend behavior.
Task4 post-review19 tests passed0.09s; commitbab38a37. Actual two isolated provider installs observed DuckDB SQL versionsv1.1.3/v1.2.2, complete mapping, zero acquisition failures; /tmp/ma235-engine-smoke.py PASSED9.81s.
Task6 disposable localGit/loopback-HTTP smoke passed2.02s (candidate/ledger/sync allowlists, expected-head refusal, bootstrap, concurrent append, rejection dedup). LiveGitHub unproven; additional securityreview repairs underway.
