# Hooshball BSD live bot

Live football-event notifier for the BSD Football API v2, using GitHub Actions and Telegram.

## Project structure

- `src/` contains the live application, API client, state manager, event formatting/adjudication, translations, and image renderer.
- `src/assets/` contains the production brand logo and translation data.
- `tests/` contains offline tests, provider diagnostics, and manual replay/preview runners; the live bot no longer imports application code from this directory.

## Runtime architecture

- Fixture discovery scans the next 24 hours at most once per hour and applies the selection rules in 'config/auto_matches.json', 'config/source_catalog.json', and the verified IDs/stages in 'config/bsd_mapping.json'.
- A selected mapped club overrides competition stage. Competition modes 'all', 'from', 'final_only', and 'team_only' are supported; unknown competition mappings and unresolved stages fail closed.
- Manually pinned BSD event IDs in 'data/manual_matches.json' are kept separately from automatically discovered fixtures.
- Near kickoff or during live play, the bot makes one aggregate request to '/events/live/' rather than fetching every selected event detail once per minute.
- Per-match events are consumed incrementally from '/events/{id}/commentary/?since=<last-line-id>'. Stable commentary IDs and per-message delivery markers prevent normal replay duplicates.
- The disruption feed '/fixtures/changes/' is checked every five minutes to apply postponements, cancellations, suspensions, and kickoff changes. A postponed match is refreshed at most hourly until BSD supplies 'replaced_by'; the replacement event is then added to the queue. Old cancelled/abandoned/suspended records are pruned after 48 hours. A postponed match without a replacement ID is retained for up to 14 days and checked hourly for the first day, then every six hours; a known replacement is retained until it enters the queue.
- Confirmed lineups are checked every five minutes, starting 75 minutes before kickoff. Predicted lineups are not announced as official.
- Full-time result cards are sent when a finished status is confirmed, including extra-time and penalty-shootout scores when the API publishes them. Final team and player statistics are first checked after a five-minute settling period, every five minutes through the 55-minute target, every 15 minutes until three hours, then hourly until 48 hours after the recorded finish. The one-hour mark is a delivery target, not a hard stop: late provider data is still collected. Empty, incomplete or unavailable data is not marked as successfully sent.
- Rescinded red cards are filtered using the incident record. A later VAR rescission of an already-announced red card generates a correction message. Goal-cancellation announcements require a final disallowance decision, not a generic VAR review.
- Yellow cards, substitutions, and half-time announcements are intentionally not sent.
- The existing Hooshball image-card design and Persian team/competition translations are retained.

## BSD API key configuration

The preferred configuration supports an arbitrary number of keys without adding a new workflow environment line for each one.

### Preferred: multiline secret

In GitHub, open **Settings → Secrets and variables → Actions**.

Create a repository secret named 'BZZOIRO_API_KEYS' and put one API token on each line:

~~~text
token-from-account-one
another-token-from-account-one
token-from-account-two
~~~

Optionally create a repository variable named 'BZZOIRO_API_KEY_GROUPS' with one account label per token, in the same order:

~~~text
account-one
account-one
account-two
~~~

Keys with the same label are treated as keys belonging to one BSD account and share one daily quota. A different label means a genuinely different BSD account. If the group variable is omitted, all multiline keys are conservatively treated as one account.

**Important:** BSD's free football quota is 7,500 requests per account per day and resets at midnight UTC. Two keys from the same BSD account do not create two daily quotas. Additional quota is not obtained merely by adding more keys to the same account. BSD also publishes a fair-use policy, so do not use account rotation to evade provider limits.

### Legacy compatibility

The existing secrets 'BZZOIRO_API_KEY' through 'BZZOIRO_API_KEY20' remain supported. They are treated as one account by default. To label legacy keys from different accounts, add repository variables named 'BZZOIRO_API_ACCOUNT', 'BZZOIRO_API_ACCOUNT2', and so on, using the same account label for keys from the same account.

The API client reads BSD's 'RateLimit' and 'Retry-After' headers. A daily-quota exhaustion blocks that account group until its reset time; the per-IP burst limit is handled separately. Run reports count API request attempts and image download attempts separately; image downloads are not included in the API request counter. API tokens and authorization headers are never written to runtime state or logs.

The BSD API uses 'Authorization: Token <key>'.

## Running

Main workflow: '.github/workflows/live-football-bot.yml'

- A push to 'main' runs tests and an API-backed dry run. It does not send Telegram messages.
- Manual workflow dispatch defaults to dry run. Turn dry run off only when deliberately sending real Telegram messages from 'main'.
- A manual run on a non-main branch is forced to dry run and cannot persist state to 'main'.
- '.github/workflows/ci.yml' runs offline tests on branch pushes and pull requests.
- **No workflow in this repository has a scheduled trigger.** Use the external scheduler to invoke the workflow at the chosen cadence.

## Manual match requests

Manual requests are queued separately in 'data/manual_match_requests.json'. A request contains the home team, away team, and the match date in Gregorian format (the date as observed in Tehran):

~~~json
{
  "requests": [
    {
      "home": "Ajax",
      "away": "Feyenoord",
      "date": "2027-01-18",
      "status": "pending"
    }
  ]
}
~~~

When a request is pushed to 'main', GitHub Actions uses the configured BSD API keys to search that date, verifies the home/away teams and Tehran-local match date, and adds the actual BSD event ID plus fixture metadata to 'data/manual_matches.json'. A unique match is pinned; no match stays pending for a retry every six hours; ambiguous results are marked 'needs_disambiguation' with candidate IDs instead of guessing. The resolver reuses the repository's account-aware API client and persisted quota state.

Manual entries bypass automatic team/competition selection and are kept separate from automatic selection. If a fixture is already queued automatically, the manual pin takes priority without resetting sent-message markers. Use BSD event IDs only; do not put FotMob IDs in either file.

## Persistence and delivery semantics

The bot stores fixture selection, the last commentary line ID, disruption-feed cursor, account-quota cooldowns, and per-notification markers in 'data/runtime_state.json'. Runtime-state writes are atomic and heartbeat-only changes are skipped, avoiding a Git commit on every poll when no meaningful state changes.

A notification marker is written only after Telegram confirms a message. Dry runs never mark notifications as sent or advance the production commentary cursor. A hard runner termination between Telegram accepting a message and the next state commit can still cause a duplicate on a later run; Telegram and Git commits cannot be made one atomic transaction.

## Current data coverage limits

Competition/team mappings are deliberately not guessed. The current checked mapping has all 15/15 selected teams matched, but only 20/30 configured competitions matched. Unmapped competitions remain ineligible unless a selected mapped club qualifies. AFC Champions League Elite and AFC Champions League Two were not confirmed as currently synced by BSD in the last mapping audit. Re-run the mapping diagnostics before treating the configured competition list as fully covered.

## Validation

The offline suite checks competition selection, graphic rendering, runtime persistence, event-status normalization, commentary/VAR logic, and account-aware quota handling. API-backed discovery and live-feed behavior still depend on current BSD provider data and must be monitored through the uploaded run report.
