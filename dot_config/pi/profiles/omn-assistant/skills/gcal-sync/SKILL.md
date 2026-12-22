---
name: gcal-sync
description: "Use after a verified Taskwarrior schedule exists for the current week,
  or when the user asks to sync, push, publish, or update their Google Calendar
  from Taskwarrior."
metadata:
  type: procedure
---

# gcal-sync: publish the managed week to Google Calendar

The bundled script `bin/gcal-sync` (relative to this skill's root) mirrors the
current Monday-through-Sunday week from Taskwarrior into the dedicated
`managed` Google Calendar.

## Ownership boundaries

- Taskwarrior is authoritative; the calendar is a view.
- Events are matched one-to-one to tasks through the `taskUuid` extended
  property. Each run reconciles the window: tasks without an event are
  inserted, changed tasks are patched in place (Taskwarrior wins every field,
  including any manual Google-side edit), events whose task was deleted are
  recolored in place (✗ prefix, grape) as a visible user cancellation — this
  is data-driven (the deleted record still exists in Taskwarrior), so every
  sync run does it, and the on-exit hook only fires a plain sync for
  promptness; events with no `taskUuid`, a duplicate uuid, or a purged task
  (no record left at all) are deleted. A clean rerun performs zero writes.
- The export includes completed tasks, so items finished earlier in the week
  survive later runs as gray, check-marked events until the window rolls over.
- Two task forms are synced: timed tasks (`starttime`+`endtime`) become timed
  events; date-only tasks (a `scheduled` day, no times yet) become
  banana-yellow all-day previews prefixed with \u25d1, so upcoming work stays
  visible before the morning scheduling pass. When times are staged later,
  the same uuid migrates the preview into a timed slot on the next run.
- Events outside the window are never read, modified, or deleted, so previous
  weeks' schedules remain available as history.
- Never touch any calendar other than `managed`, and never write calendar state
  back into Taskwarrior or omn.
- An on-exit hook at `~/.task/hooks/on-exit-gcal-sync` re-syncs automatically
  whenever the user completes a `+managed` task or deletes a task; do not add
  a second manual sync after such completions.

## Deletion semantics (user-set contract, 2026-10-07)

- `task delete` — the USER's operation (done by them, or by the agent at
  their explicit request). The deleted record stays in Taskwarrior, so any
  sync run recolors the event purple (✗ grape) as a visible cancellation.
- `agent-task-del` (`~/.config/pi/profiles/omn-assistant/bin/agent-task-del`)
  — the AGENT's cleanup operation (undoing its own mistakes, dropping solver
  debris): delete (hooks off) + purge, so the task is gone entirely — no
  deleted record, no marker — and the helper's plain sync removes the event.
- Never convert one into the other: an agent cleanup must not leave a deleted
  record behind, and a user cancellation must not be purged.

## Authorization

- Credentials live in `config/gcal-sync/client_secret.json` and
  `config/gcal-sync/token.json`; the script refreshes the access token by
  itself and writes it atomically.
- Google expires refresh tokens after **7 days** while the OAuth client sits in
  the *Testing* publishing status. A weekly `invalid_grant` therefore means
  "re-authorize", not "the sync is broken": have the user run
  `gcal-sync --auth` in an interactive terminal. Publishing the OAuth consent
  screen removes the 7-day limit permanently.
- For SSH/headless use, run `gcal-sync --auth --no-browser`. Plain `--auth`
  automatically uses this mode when `SSH_CONNECTION`, `SSH_CLIENT`, or `SSH_TTY`
  is present; a failed local browser launch also falls back to it.
  Open the printed Google sign-in link on your own computer. After approval,
  copy the **full redirected localhost URL** from the address bar and paste it
  into the waiting terminal, not chat. A connection-refused page is expected:
  no SSH tunnel or working callback connection is needed in paste-back mode.
  Interactive pastes are hidden. Only a URL matching this attempt's redirect
  and OAuth state is accepted; PKCE also binds the token exchange to this run.
- `--auth` only updates authorization; it never syncs calendar events. Run a
  separately authorized sync afterward. `--help` lists the supported flags.
- Every failure is appended to `~/.local/state/gcal-sync.log` (the on-exit
  completion hook runs detached and would otherwise fail silently); read the
  tail of that file when the user reports that the calendar stopped updating.

## Procedure

1. Confirm the weekly or daily schedule has just been verified (the daily brief's
   final `task schedule` check, Stage 5 of `schedule-day`, or Stage 6 of
   `plan-assignments`). Do not sync an unverified or stale schedule; rebuild it
   first with the owning skill.
2. Run this skill's bundled script at its skill-root-relative path,
   `bin/gcal-sync`;
   on this machine that resolves to
   `~/.config/pi/profiles/omn-assistant/skills/gcal-sync/bin/gcal-sync`.
3. On exit code 2 (not authorized), tell the user to run `gcal-sync --auth`
   themselves, or `gcal-sync --auth --no-browser` over SSH, and complete the
   consent/paste-back flow in their terminal. Do not authenticate on their
   behalf or ask them to paste the redirect URL into chat.
4. Report new/updated/unchanged/removed counts from the script output. Treat any
   `SYNC FAILED` line as a required fix-and-rerun, not as success.
   success.
5. Tasks that carry `scheduled` within the week but lack `starttime`/`endtime`
   are skipped and reported. If such tasks should be timed, return them to
   `schedule-day`; never invent times here so they can be pushed.
6. Skipped-task rows mention nothing about due dates: `due` travels in the event
   description only; it never becomes a calendar deadline popup unless the user
   asks for one.
