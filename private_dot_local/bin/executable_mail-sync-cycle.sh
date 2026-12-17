#!/bin/sh
# Full serialized mail sync cycle:
#   mbsync (IMAP <-> Maildir) -> notmuch index -> reconcile server-only mail
#   (fixes mbsync blind spots from Exchange UID recycling), then a second
#   mbsync + notmuch pass if the reconcile moved anything.
#
# The reconcile step is gated to run at most once every 10 minutes (stamp
# file): it scans every folder's headers on the server (expensive, ~15-30s),
# while blind spots are rare. The frequent triggers (goimapnotify on new
# mail, aerc's 1m poll, the 5m timer) stay fast and never hold the sync lock
# for long, so the archive script's lean sync does not starve.
# Sync each account separately: one failing/locked-out account (e.g. Gmail
# before its first OAuth authorization) must not abort the cycle for the others.
# Gmail only joins once the initial backlog sync has finished (stamp file), so a
# backlog pull in a manual pane never races the cycle's own mbsync.
mbsync_all() {
    accts="utdallas"
    [ -f "${XDG_STATE_HOME:-$HOME/.local/state}/mail-router/gmail_backlog_done" ] && accts="$accts gmail"
    for acct in $accts; do
        timeout 240 mbsync "$acct" || echo "mail-sync: mbsync $acct failed (continuing)" >&2
    done
}

index_new() {
    # Bounded: a wedged indexer must never hold sync.lock forever. The limit
    # covers both the initial backlog index and the post-new routing backlog.
    timeout 600 notmuch new || echo "mail-sync: notmuch new failed or timed out (continuing)" >&2
}

mbsync_all
index_new

STAMP="${XDG_STATE_HOME:-$HOME/.local/state}/mail-router/reconcile.last"
if [ -n "$MAIL_SYNC_FORCE_RECONCILE" ] || [ ! -f "$STAMP" ] ||
   [ $(( $(date +%s) - $(stat -c %Y "$STAMP" 2>/dev/null || echo 0) )) -ge 600 ]; then
    set +e
    REC=$(timeout 300 /home/zlare/.local/bin/mbsync-reconcile.py 2>&1)
    rc=$?
    set -e
    printf '%s\n' "$REC"
    # only refresh the stamp on success, so a failed run retries next cycle
    if [ $rc -eq 0 ]; then
        touch "$STAMP"
    fi
    case "$REC" in
      *'REUIDED='[1-9]*)
        mbsync_all
        index_new
        ;;
    esac
fi