#!/bin/sh
# collect_agent_media.sh: copy the images a harness showed its model, but keeps outside the trial's log directory, into
# /logs/agent so that the trial's record holds their bytes (docs/protocol/running.md "Agent logs": every trial's record
# rebuilds into ShareRUA rows; scripts/check_sharerua_recoverable.py checks it). Runs INSIDE the trial container, as
# the agent user, after the harness has ended and before the container is torn down. POSIX sh and coreutils only.
#
# Harbor's native agents need none of it (their sessions embed the images, and the usage gateway's raw capture holds
# every request). It is for harnesses whose own logs keep only references:
#
#   antigravity-cli (agy 1.3): a `view_file` image reaches the model as bytes but agy's transcript keeps only its path,
#     ~/.gemini/antigravity-cli/brain/<conversation>/.tempmediaStorage/<file>; Harbor collects the transcript, not that dir.
#       collect_agent_media.sh agy  /logs/agent/agy-media      [--newer <marker file>] [--home <agy home>]
#   DeepSeek Harness (dsh): the session log keeps attachment ids ("attachmentId": "sha256:<hex>"); the bytes live in
#     dsh's attachment store under $DSH_HOME.
#       collect_agent_media.sh dsh  /logs/agent/dsh-attachments --home <DSH_HOME> --sessions /logs/agent/dsh-sessions
#   anything else: every regular file under the given directories.
#       collect_agent_media.sh files /logs/agent/<name> <dir> [<dir> ...]
#
# Output, deduplicated by content within the trial: <out>/<sha256>[.<ext>] once per distinct file, and <out>/index.tsv,
# one line per source file: <ref> TAB <sha256> TAB <bytes> TAB <stored name>, where <ref> is the path the harness wrote
# into its log (agy, files) or the attachment id it references (dsh). MEDIA_MAX_MB (default 2048) caps the bytes copied
# per trial; past it a file is listed with stored name "-" (index.tsv keeps the reference, the bytes are not kept).
# Always exits 0: a failed collection must never fail the trial; check_sharerua_recoverable.py reports what is missing.
set -u
kind="${1:-}"; out="${2:-}"
[ -n "$kind" ] && [ -n "$out" ] || { sed -n 2,25p "$0"; exit 0; }
shift 2
newer=""; home=""; sessions=""
dirs=""
while [ $# -gt 0 ]; do
  case "$1" in
    --newer) newer="${2:-}"; shift 2 ;;
    --home) home="${2:-}"; shift 2 ;;
    --sessions) sessions="${2:-}"; shift 2 ;;
    *) dirs="$dirs
$1"; shift ;;
  esac
done
max=$(( ${MEDIA_MAX_MB:-2048} * 1024 * 1024 ))
mkdir -p "$out" 2>/dev/null || exit 0
idx="$out/index.tsv"; : > "$idx"
tmp="${TMPDIR:-/tmp}/efe-media.$$"; : > "$tmp.list"
trap 'rm -f "$tmp.list" "$tmp.ids"' EXIT

sha() {  # <file> -> hex sha256
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
  elif command -v shasum >/dev/null 2>&1; then shasum -a 256 "$1" | cut -d' ' -f1
  elif command -v openssl >/dev/null 2>&1; then openssl dgst -sha256 -r "$1" | cut -d' ' -f1
  else python3 -c 'import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$1"; fi
}
total=0
keep() {  # <file> <ref>
  f="$1"; ref="$2"
  [ -f "$f" ] && [ ! -L "$f" ] || return 0
  h=$(sha "$f") || return 0
  [ -n "$h" ] || return 0
  n=$(wc -c < "$f" | tr -d ' ')
  base=$(basename "$f"); ext=""
  case "$base" in *.*) ext=".${base##*.}" ;; esac
  case "$ext" in *[!A-Za-z0-9.]*|.????????*) ext="" ;; esac
  name="$h$ext"
  if [ -e "$out/$name" ]; then :                                   # the same bytes already kept
  elif [ $((total + n)) -le "$max" ]; then cp -- "$f" "$out/$name" 2>/dev/null && total=$((total + n)) || name="-"
  else name="-"; fi
  printf '%s\t%s\t%s\t%s\n' "$ref" "$h" "$n" "$name" >> "$idx"
}

case "$kind" in
  agy)
    root="${home:-$HOME/.gemini/antigravity-cli}/brain"
    [ -d "$root" ] || exit 0
    if [ -n "$newer" ] && [ -e "$newer" ]; then
      find "$root" -path '*/.tempmediaStorage/*' -type f -newer "$newer" > "$tmp.list" 2>/dev/null
    else
      find "$root" -path '*/.tempmediaStorage/*' -type f > "$tmp.list" 2>/dev/null
    fi
    while IFS= read -r f; do keep "$f" "$f"; done < "$tmp.list"
    ;;
  dsh)
    [ -n "$home" ] && [ -d "$home" ] || exit 0
    # the attachment ids the session logs reference (main session, subagents, forks)
    grep -rhoE 'sha256:[0-9a-f]{64}' "${sessions:-/logs/agent/dsh-sessions}" 2>/dev/null | sort -u | cut -d: -f2 > "$tmp.ids"
    [ -s "$tmp.ids" ] || exit 0
    find "$home" -type f -size -65536k ! -name '*.yml' ! -name '*.yaml' ! -name '*.lock' ! -path '*/node_modules/*' \
      > "$tmp.list" 2>/dev/null
    while IFS= read -r f; do
      h=$(sha "$f") || continue
      if grep -qx "$h" "$tmp.ids"; then keep "$f" "sha256:$h"; continue; fi
      for id in $(printf '%s\n' "$f" | grep -oE '[0-9a-f]{64}' | sort -u); do
        grep -qx "$id" "$tmp.ids" && keep "$f" "sha256:$id"       # a store that wraps the bytes, named by the id
      done
    done < "$tmp.list"
    ;;
  files)
    printf '%s\n' "$dirs" | while IFS= read -r d; do
      [ -n "$d" ] && [ -d "$d" ] && find "$d" -type f
    done > "$tmp.list" 2>/dev/null
    while IFS= read -r f; do keep "$f" "$f"; done < "$tmp.list"
    ;;
  *) echo "collect_agent_media.sh: unknown kind $kind (agy | dsh | files)" >&2 ;;
esac
exit 0
