# Hooshball BSD live bot

Production-oriented live match notifier built around the BSD Football API v2.

## Current implementation

- Scans the next 24 hours of BSD fixtures and applies the existing eligibility rules from `config/auto_matches.json`, `config/source_catalog.json`, and the verified BSD IDs/stages in `config/bsd_mapping.json`.
- A mapped selected club overrides competition stage, as in the previous selector.
- Competition modes `all`, `from`, `final_only`, and `team_only` are retained. Unknown competitions and unresolved stages fail closed.
- Manually pinned BSD event IDs in `data/manual_matches.json` are preserved separately from automatically discovered fixtures.
- Stores discovered fixture IDs and match metadata in `data/runtime_state.json`; discovery is refreshed at most once per hour, while every minute run reuses the saved queue.
- Tracks each notification in the same persistent state file; dry-run executions also save the fixture queue but never mark unsent notifications as sent.
- Sends confirmed starting lineups, kickoff, each valid goal, final VAR goal cancellation, red cards, full-time result, team statistics, and top-rated players.
- Yellow cards, substitutions, and half-time announcements are intentionally not sent.
- Reuses the existing Hooshball image-card design and Persian team/competition translations.

## GitHub Actions secrets

Configure these repository Actions secrets:

- `BZZOIRO_API_KEY` (first key)
- `BZZOIRO_API_KEY2`
- `BZZOIRO_API_KEY3`
- `BZZOIRO_API_KEY4`
- `BZZOIRO_API_KEY5`
- `BZZOIRO_API_KEY6`
- `BZZOIRO_API_KEY7`
- `BZZOIRO_API_KEY8`
- `BZZOIRO_API_KEY9`
- `BZZOIRO_API_KEY10`
- `BZZOIRO_API_KEY11`
- `BZZOIRO_API_KEY12`
- `BZZOIRO_API_KEY13`
- `BZZOIRO_API_KEY14`
- `BZZOIRO_API_KEY15`
- `BZZOIRO_API_KEY16`
- `BZZOIRO_API_KEY17`
- `BZZOIRO_API_KEY18`
- `BZZOIRO_API_KEY19`
- `BZZOIRO_API_KEY20`
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`

The BSD API uses `Authorization: Token <key>`.

## BSD API key slots

Add whichever keys you have as GitHub Actions repository secrets. Use exactly these names in order:

```text
BZZOIRO_API_KEY
BZZOIRO_API_KEY2
BZZOIRO_API_KEY3
BZZOIRO_API_KEY4
BZZOIRO_API_KEY5
BZZOIRO_API_KEY6
BZZOIRO_API_KEY7
BZZOIRO_API_KEY8
BZZOIRO_API_KEY9
BZZOIRO_API_KEY10
BZZOIRO_API_KEY11
BZZOIRO_API_KEY12
BZZOIRO_API_KEY13
BZZOIRO_API_KEY14
BZZOIRO_API_KEY15
BZZOIRO_API_KEY16
BZZOIRO_API_KEY17
BZZOIRO_API_KEY18
BZZOIRO_API_KEY19
BZZOIRO_API_KEY20
```

At least one key must be configured; any of the 20 slots may be used, and the remaining slots may stay empty. I cannot create repository secrets through this code change, so add the values in GitHub **Settings → Secrets and variables → Actions**.

## Running

Workflow: `.github/workflows/live-football-bot.yml`

- Pushes to `main` run tests and an API-backed dry run; no Telegram messages are sent.
- Manual workflow dispatch defaults to dry run. Turn dry run off only when deliberately sending Telegram messages.
- **No workflow in this repository has a scheduled trigger.** All runs are manual or event-triggered.
- The API client rotates through all configured keys between requests and retries a request with the next key after HTTP 401, 403, or 429 responses. Empty key slots are ignored.

## Manual matches

Add BSD event IDs to `data/manual_matches.json`:

```json
{
  "matches": [
    { "event_id": 123456 }
  ]
}
```

Manual entries bypass automatic selection but still use BSD event IDs. Do not put FotMob IDs in this file.

## Persistence and delivery semantics

The bot writes notification markers only after Telegram confirms a message. Successful workflow runs persist `data/runtime_state.json` back to `main`, including dry runs, so the discovered fixture queue and hourly discovery timestamp survive between executions. Dry runs never mark notifications as sent. As with any remote messaging system, a hard runner termination between Telegram accepting a message and the next state commit can still cause a duplicate on a later run; Telegram and Git commits cannot be made one atomic transaction.

## Important data coverage limits

Competition/team mappings are deliberately not guessed. The current mapping audit had 15/15 selected teams matched, but only 20/30 configured competitions matched. Unmapped competitions remain ineligible unless a selected mapped club qualifies. AFC Champions League Elite and AFC Champions League Two were not confirmed as currently synced by BSD in the earlier provider checks.

The project is intended to run from `main` after promotion.
