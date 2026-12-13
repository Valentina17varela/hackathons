"""Build and verify the three December submission artifacts.

From the repository checkout run:

    python code/tools/package.py

(use the virtual environment's Python: the verification step reruns
pytest, the agent, the validator and the evaluator with the same
interpreter).

What it does, in order:

1. Recreate a clean ``submission-stage/`` directory (git-ignored).
2. Stage ``code/`` there, excluding caches, virtual environments,
   editor files and anything secret-prone; the supplied ``dataset/``,
   ``log.txt`` and ``output.csv`` never enter ``code.zip``
   (SUBMISSION.md: the dataset and generated submissions are excluded).
3. Build ``code.zip`` at the repository root with the staged files at
   the archive root (no enclosing directory, no nested zip), sorted
   paths and fixed timestamps so rebuilds are byte-stable.
4. Verify ``code.zip`` by extracting it into a fresh temp directory and
   running, with the dataset of the checkout: pytest, the agent (full
   500-case run), the contract validator and the independent
   evaluator. The regenerated CSV must be byte-identical (SHA-256) to
   the submitted ``output.csv``, and the dataset .sqlite files must be
   unchanged (CON-03).
5. Stage the Claude Code session traces and build ``agent-trace.zip``.
6. Build ``chat_transcript.zip`` with exactly ``log.txt`` and
   ``agent-trace.zip`` at its root (CON-06).
7. Scan every file inside all three archives for secrets and print the
   result.

Python 3.9, standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CODE_DIR = REPO / "code"
STAGE = REPO / "submission-stage"
DATASET = REPO / "dataset"
OUTPUT_CSV = REPO / "output.csv"
LOG_TXT = REPO / "log.txt"

# files never staged into code.zip (SUBMISSION.md Code ZIP rules)
CODE_IGNORE = shutil.ignore_patterns(
    "__pycache__",
    "*.pyc",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    "venv",
    "node_modules",
    ".DS_Store",
    ".idea",
    ".vscode",
    "*.swp",
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "cache",
)

# fixed archive timestamp so rebuilds are byte-identical
_ZIP_STAMP = (1980, 1, 1, 0, 0, 0)

_SQLITE_FILES = [
    "ab_tests.sqlite",
    "ad_limits.sqlite",
    "ads.sqlite",
    "case_scopes.sqlite",
    "delivery_report.sqlite",
    "outcome_reports.sqlite",
    "secondary_reports.sqlite",
    "video_segment_metrics.sqlite",
]

# secret patterns: name, compiled regex over the decoded file bytes.
# The sk- patterns require the real provider key shapes (sk-ant-...,
# sk-proj-..., bare 20+ alphanumerics) so that ordinary words that
# merely contain "sk-" (e.g. <task-notification> in session
# transcripts, or this scanner's own label text quoted in a
# conversation about the scan) are not flagged.
_SECRET_PATTERNS = [
    ("anthropic-key-assignment",
     re.compile(r"ANTHROPIC_API_KEY\s*=\s*['\"]?[A-Za-z0-9_\-]{8,}")),
    ("anthropic-live-key",
     re.compile(r"(?<![A-Za-z0-9_\-])sk-ant-[A-Za-z0-9_\-]{8,}")),
    ("openai-style-key",
     re.compile(r"(?<![A-Za-z0-9_\-])sk-(?:proj|svc|acct|admin)-[A-Za-z0-9_\-]{10,}")),
    ("legacy-openai-key",
     re.compile(r"(?<![A-Za-z0-9_\-])sk-[A-Za-z0-9]{20,}")),
    ("private-key-block",
     re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("bearer-token", re.compile(r"Bearer\s+[A-Za-z0-9._\-]{15,}")),
    ("api-key-literal",
     re.compile(r"api[_-]?key['\"]?\s*[:=]\s*['\"][A-Za-z0-9_\-]{16,}['\"]")),
    ("github-token", re.compile(r"ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")),
    ("aws-access-key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("slack-token", re.compile(r"xox[bap]-[A-Za-z0-9\-]{10,}")),
]


def _log(message):
    print(message, flush=True)


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _dataset_digests():
    return {name: _sha256(DATASET / name) for name in _SQLITE_FILES}


def _zip_write(zip_path, entries):
    """entries: list of (archive_name, source_path). Sorted, fixed stamp."""
    zip_path = Path(zip_path)
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, source in sorted(entries):
            info = zipfile.ZipInfo(name, date_time=_ZIP_STAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            with open(source, "rb") as handle:
                archive.writestr(info, handle.read())


def _collect_files(root, prefix=""):
    """(archive_name, path) for every file under root, sorted."""
    entries = []
    for path in sorted(Path(root).rglob("*")):
        if path.is_file():
            entries.append((prefix + path.relative_to(root).as_posix(), path))
    return entries


def stage_code():
    """Stage code/ into submission-stage/code (clean, exclusions applied)."""
    target = STAGE / "code"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(CODE_DIR, target, ignore=CODE_IGNORE)
    return target


def build_code_zip(staged_code):
    entries = _collect_files(staged_code)
    _zip_write(REPO / "code.zip", entries)
    return entries


def _run(command, cwd, what):
    # DATASET_DIR points tests/conftest.py at the checkout's dataset:
    # inside the temp extract, its default (<parents[2]>/dataset) does
    # not exist
    env = dict(os.environ)
    env["DATASET_DIR"] = str(DATASET)
    result = subprocess.run(
        command,
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
    )
    output = result.stdout.decode("utf-8", errors="replace")
    ok = result.returncode == 0
    _log("  %s: %s (exit %d)" % (what, "OK" if ok else "FAILED", result.returncode))
    tail = "\n".join(output.strip().splitlines()[-5:])
    if tail:
        for line in tail.splitlines():
            _log("    | %s" % (line,))
    if not ok:
        raise SystemExit("verification failed at step: %s" % (what,))
    return output


def verify_code_zip():
    """Extract code.zip into a fresh temp dir and rerun everything.

    Mirrors the README layout: the archive is extracted into a
    ``code/`` subfolder with a copy of the kickoff ``dataset/`` beside
    it, and every documented command is run with relative paths from
    that folder, exactly as a fresh evaluator would.
    """
    _log("verifying code.zip: extract into a fresh directory and rerun")
    dataset_before = _dataset_digests()
    extract = Path(tempfile.mkdtemp(prefix="codezip-verify-"))
    verify = extract / "submit"
    try:
        verify.mkdir()
        with zipfile.ZipFile(REPO / "code.zip") as archive:
            archive.extractall(str(verify / "code"))
        shutil.copytree(DATASET, verify / "dataset")
        rerun_csv = verify / "output.csv"

        _run(
            [
                sys.executable, "code/main.py",
                "--requests", "dataset/marketing_requests.csv",
                "--out", "output.csv",
                "--dataset", "dataset",
            ],
            verify,
            "agent full run (500 cases)",
        )
        if rerun_csv.read_bytes() != OUTPUT_CSV.read_bytes():
            raise SystemExit(
                "regenerated CSV is NOT byte-identical to output.csv"
            )
        _log(
            "  byte-identical to output.csv: yes "
            "(sha256 %s)" % (_sha256(rerun_csv),)
        )
        _run(
            [
                sys.executable, "code/validate_output.py",
                "--output", "output.csv",
                "--requests", "dataset/marketing_requests.csv",
                "--dataset", "dataset",
                "--check-order",
            ],
            verify,
            "contract validator (C01-C20)",
        )
        evaluator_out = _run(
            [
                sys.executable, "code/evaluation/main.py",
                "--requests", "dataset/marketing_requests.csv",
                "--output", "output.csv",
                "--out", "evaluation_rerun.md",
                "--dataset", "dataset",
            ],
            verify,
            "independent evaluator",
        )
        if "FAIL 0" not in evaluator_out:
            raise SystemExit("evaluator reported failures: %r" % (evaluator_out,))
        # pytest last: some tests read the generated output.csv of the
        # layout they run in
        _run(
            [sys.executable, "-m", "pytest", "code/tests", "-q"],
            verify,
            "pytest",
        )
    finally:
        shutil.rmtree(extract, ignore_errors=True)
    if _dataset_digests() != dataset_before:
        raise SystemExit("dataset .sqlite files changed during verification")
    _log("  dataset unchanged (sha256 of all .sqlite files equal)")


# a transcript modified within this window is treated as still open
# (agent_trace_instructions.md: finish a session before copying its
# files); it joins the archive on a later rerun after it closes
_OPEN_WINDOW_SECONDS = 15 * 60


def stage_agent_trace():
    """Stage the Claude Code session JSONLs of this checkout.

    Includes every session transcript of the project history directory
    plus its sidecar session folders, except transcripts modified
    within the last 15 minutes, which are assumed still open. Close the
    session, wait, and rerun to include them.
    """
    import time

    slug = str(REPO).replace("/", "-")
    history = Path.home() / ".claude" / "projects" / slug
    target = STAGE / "agent-trace" / "claude-code"
    if not history.is_dir():
        _log("warning: no Claude Code history directory at %s" % (history,))
        return []
    transcripts = sorted(history.glob("*.jsonl"))
    if not transcripts:
        _log("warning: no session transcripts found in %s" % (history,))
        return []
    cutoff = time.time() - _OPEN_WINDOW_SECONDS
    open_now = [
        path for path in transcripts if path.stat().st_mtime > cutoff
    ]
    staged = [path for path in transcripts if path not in open_now]
    _log(
        "agent-trace: staging %d session transcripts from %s"
        % (len(staged), history)
    )
    for path in open_now:
        _log(
            "  excluded (modified within the last %d minutes, treated as "
            "still open; rerun after it closes): %s"
            % (_OPEN_WINDOW_SECONDS // 60, path.name)
        )
    entries = []
    for transcript in staged:
        shutil.copy2(transcript, target / transcript.name)
        entries.append(
            (
                "agent-trace/claude-code/%s" % (transcript.name,),
                target / transcript.name,
            )
        )
        sidecar = history / transcript.stem
        if sidecar.is_dir():
            for path in sorted(sidecar.rglob("*")):
                if path.is_file():
                    relative = path.relative_to(history)
                    destination = STAGE / "agent-trace" / relative
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, destination)
                    entries.append(
                        (
                            "agent-trace/%s" % (relative.as_posix(),),
                            destination,
                        )
                    )
    return entries


def build_agent_trace_zip(entries):
    _zip_write(REPO / "agent-trace.zip", entries)
    return entries


def build_chat_transcript_zip():
    _zip_write(
        REPO / "chat_transcript.zip",
        [
            ("log.txt", LOG_TXT),
            ("agent-trace.zip", REPO / "agent-trace.zip"),
        ],
    )


def secret_scan():
    """Scan every member of the three archives; print the findings."""
    findings = []
    archives = [
        REPO / "code.zip",
        REPO / "agent-trace.zip",
        REPO / "chat_transcript.zip",
    ]
    for archive_path in archives:
        with zipfile.ZipFile(archive_path) as archive:
            for info in archive.infolist():
                name = info.filename
                if name.endswith(".zip"):
                    # chat_transcript.zip embeds agent-trace.zip; its
                    # members are scanned through their own archive
                    continue
                if os.path.basename(name) == ".env" or os.path.basename(
                    name
                ).startswith(".env."):
                    findings.append((archive_path.name, name, "env-file", ""))
                    continue
                text = archive.read(info).decode("utf-8", errors="ignore")
                for label, pattern in _SECRET_PATTERNS:
                    for match in pattern.finditer(text):
                        snippet = match.group(0)
                        findings.append(
                            (
                                archive_path.name,
                                name,
                                label,
                                snippet[:10] + "...[redacted]",
                            )
                        )
    _log("secret scan over %d archives: %d findings" % (len(archives), len(findings)))
    for archive_name, member, label, snippet in findings:
        _log("  FINDING %s in %s:%s (%s)" % (label, archive_name, member, snippet))
    return findings


def _zip_stats(path):
    with zipfile.ZipFile(path) as archive:
        members = [info for info in archive.infolist() if not info.is_dir()]
    return path.stat().st_size, len(members)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Build and verify the three December submission ZIPs"
    )
    parser.add_argument(
        "--skip-verify",
        action="store_true",
        help="skip the extract-and-rerun verification of code.zip",
    )
    args = parser.parse_args(argv)

    if STAGE.exists():
        shutil.rmtree(STAGE)
    STAGE.mkdir(parents=True)

    _log("1. staging code/ (clean submission-stage/, exclusions applied)")
    staged_code = stage_code()
    _log("2. building code.zip")
    code_entries = build_code_zip(staged_code)
    _log("   code.zip: %d files" % (len(code_entries),))

    if not args.skip_verify:
        verify_code_zip()
    else:
        _log("verification skipped (--skip-verify)")

    _log("3. staging the coding-agent traces")
    (STAGE / "agent-trace" / "claude-code").mkdir(parents=True, exist_ok=True)
    trace_entries = stage_agent_trace()
    _log("4. building agent-trace.zip")
    build_agent_trace_zip(trace_entries)
    _log("   agent-trace.zip: %d files" % (len(trace_entries),))

    _log("5. building chat_transcript.zip (log.txt + agent-trace.zip)")
    build_chat_transcript_zip()

    _log("6. secret scan over everything that goes into the three zips")
    findings = secret_scan()

    _log("")
    _log("=== acceptance summary ===")
    for name in ("code.zip", "agent-trace.zip", "chat_transcript.zip"):
        size, count = _zip_stats(REPO / name)
        _log(
            "%s: %s (%d bytes), %d files"
            % (name, "%.1f KB" % (size / 1024.0), size, count)
        )
    _log(
        "extract-and-rerun verification: %s"
        % ("skipped" if args.skip_verify else "PASSED (pytest, agent, "
           "validator, evaluator; CSV byte-identical; dataset unchanged)")
    )
    _log("secret scan: %d findings" % (len(findings),))
    _log("")
    _log("manual items still needed:")
    _log(
        ""
    )
    _log(
        "  2. the still-open Claude Code packaging session is excluded "
        "from agent-trace.zip; close it, then rerun "
        "python code/tools/package.py so its transcript is included"
    )
    _log(
        "  3. after any later log.txt entry, rerun "
        "python code/tools/package.py so chat_transcript.zip carries "
        "the final log"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
