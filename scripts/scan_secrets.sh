#!/usr/bin/env bash
# Dedicated secret scan (gitleaks, run from its container; the repo is mounted read-only; findings are redacted).
#   scripts/scan_secrets.sh            # all commits + the tracked files at HEAD
# Then check by hand what gitleaks cannot know: your own live secrets (tests/unit/test_no_committed_secrets.py) and personal data (names, e-mail in commit metadata).
set -euo pipefail
export MSYS_NO_PATHCONV=1
REPO="$(cd "$(dirname "$0")/.." && pwd -W 2>/dev/null || pwd)"
IMG=zricethezav/gitleaks:latest
docker run --rm -v "$REPO:/repo:ro" -e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0='*' $IMG git /repo --redact --no-banner
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
git -C "$REPO" archive HEAD | tar -x -C "$TMP"
docker run --rm -v "$(cd "$TMP" && pwd -W 2>/dev/null || echo "$TMP"):/src:ro" $IMG dir /src --redact --no-banner
