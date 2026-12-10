#!/usr/bin/env bash
# Unified, fail-closed CI rebase-and-push helper with bounded retry (W2).
#
# Usage:
#   bash scripts/ci_safe_push.sh <branch>
#
# Environment overrides (useful for deterministic local testing):
#   CI_PUSH_REMOTE           (default: origin)
#   CI_PUSH_MAX_ATTEMPTS     (default: 3)
#   CI_PUSH_BACKOFF_SECONDS  (default: 5; sleeps attempt * backoff between retries)
set -euo pipefail

BRANCH="${1:-}"
if [ -z "$BRANCH" ]; then
  echo "[ci-safe-push] ERROR: target branch argument is required." >&2
  exit 2
fi

REMOTE="${CI_PUSH_REMOTE:-origin}"
MAX_ATTEMPTS="${CI_PUSH_MAX_ATTEMPTS:-3}"
BACKOFF_BASE="${CI_PUSH_BACKOFF_SECONDS:-5}"

# Guard: ensure staged index is already committed (never silently drop staged work).
if ! git diff --cached --quiet; then
  echo "[ci-safe-push] ERROR: staged changes exist; run whitelist check and git commit before pushing." >&2
  exit 2
fi

# Discard unstaged tracked edits and untracked non-ignored runner side-effects
# ONLY inside CI (GITHUB_ACTIONS=true) or when explicitly opted in via
# CI_SAFE_PUSH_ALLOW_CLEAN=1. Locally, refuse to clean so user edits are never lost.
HAS_TRACKED_DIRTY=0
if ! git diff --quiet; then
  HAS_TRACKED_DIRTY=1
fi
HAS_UNTRACKED_DIRTY=0
if [ -n "$(git ls-files --others --exclude-standard)" ]; then
  HAS_UNTRACKED_DIRTY=1
fi

if [ "$HAS_TRACKED_DIRTY" -eq 1 ] || [ "$HAS_UNTRACKED_DIRTY" -eq 1 ]; then
  if [ "${GITHUB_ACTIONS:-}" = "true" ] || [ "${CI_SAFE_PUSH_ALLOW_CLEAN:-0}" = "1" ]; then
    if [ "$HAS_TRACKED_DIRTY" -eq 1 ]; then
      echo "[ci-safe-push] Cleaning unstaged tracked runner side-effects before rebase..."
      git checkout -- .
    fi
    if [ "$HAS_UNTRACKED_DIRTY" -eq 1 ]; then
      echo "[ci-safe-push] Cleaning untracked runner side-effects before rebase..."
      git clean -fd
    fi
  else
    echo "[ci-safe-push] ERROR: working tree has local uncommitted/untracked changes; refusing to clean outside CI." >&2
    exit 2
  fi
fi

last_reason="unknown"
last_conflicts=""

for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
  echo "[ci-safe-push] attempt ${attempt}/${MAX_ATTEMPTS} -> ${REMOTE}/${BRANCH}"

  if ! git fetch "$REMOTE" "$BRANCH"; then
    last_reason="git fetch ${REMOTE} ${BRANCH} failed"
    echo "[ci-safe-push] WARN: ${last_reason} on attempt ${attempt}/${MAX_ATTEMPTS}" >&2
  else
    # Strictly refuse -X theirs so disjoint-ownership regressions fail loudly instead of silently overwriting.
    if ! git rebase "${REMOTE}/${BRANCH}"; then
      last_conflicts="$(git diff --name-only --diff-filter=U || true)"
      last_reason="rebase conflict against ${REMOTE}/${BRANCH} (refusing -X theirs silent overwrite)"
      echo "[ci-safe-push] WARN: ${last_reason} on attempt ${attempt}/${MAX_ATTEMPTS}" >&2
      if [ -n "$last_conflicts" ]; then
        echo "[ci-safe-push] Conflicting paths:" >&2
        printf '  - %s\n' $last_conflicts >&2
      fi
      git rebase --abort || true
    else
      if git push "$REMOTE" "HEAD:${BRANCH}"; then
        echo "[ci-safe-push] PASS: pushed HEAD to ${REMOTE}/${BRANCH} on attempt ${attempt}/${MAX_ATTEMPTS}."
        exit 0
      else
        last_reason="git push ${REMOTE} HEAD:${BRANCH} rejected (remote race or hook refusal)"
        echo "[ci-safe-push] WARN: ${last_reason} on attempt ${attempt}/${MAX_ATTEMPTS}" >&2
      fi
    fi
  fi

  if [ "$attempt" -lt "$MAX_ATTEMPTS" ]; then
    sleep_s=$((attempt * BACKOFF_BASE))
    if [ "$sleep_s" -gt 0 ]; then
      echo "[ci-safe-push] Backing off ${sleep_s}s before retry..."
      sleep "$sleep_s"
    fi
  fi
done

echo "[ci-safe-push] FAIL: exhausted ${MAX_ATTEMPTS}/${MAX_ATTEMPTS} attempts pushing to ${REMOTE}/${BRANCH}." >&2
echo "[ci-safe-push] Last failure reason: ${last_reason}" >&2
if [ -n "$last_conflicts" ]; then
  echo "[ci-safe-push] Conflicting paths:" >&2
  printf '  - %s\n' $last_conflicts >&2
fi
echo "[ci-safe-push] Action: inspect concurrent workflow commits on ${REMOTE}/${BRANCH} and resolve manually if paths overlapped." >&2
exit 1
