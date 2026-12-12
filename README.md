# Hooshball BSD live bot

Production-oriented live match notifier built around the BSD Football API v2.

## Current implementation

- Scans the next 24 hours of BSD fixtures and applies the existing eligibility rules from `config/auto_matches.json`, `config/source_catalog.json`, and the verified BSD IDs/stages in `config/bsd_mapping.json`.
- A mapped selected club overrides competition stage, as in the previous selector.
- Competition modes `all`, `from`, `final_only`, and `team_only` are retained. Unknown competitions and unresolved stages fail closed.
- Manually pinned BSD event IDs in `data/manual_matches.json` are preserved separately from automatically discovered fixtures.
- Tracks each match and each notification in `data/runtime_state.json`.
- Sends confirmed starting lineups, kickoff, each valid goal, final VAR goal cancellation, red cards, full-time result, team statistics, and top-rated players.
- Yellow cards, substitutions, and half-time announcements are intentionally not sent.
- Reuses the existing Hooshball image-card design and Persian team/competition translations.

## GitHub Actions secrets

Configure these repository Actions secrets:

- `BZZOIRO_API_KEY`
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`

The BSD API uses `Authorization: Token <key>`.

## Running

Workflow: `.github/workflows/live-football-bot.yml`

- Experimental branch pushes run tests and an API-backed dry run; no Telegram messages are sent.
- Manual workflow dispatch defaults to dry run. Turn dry run off only when deliberately testing Telegram delivery.
- The five-minute schedule is defined in the workflow. GitHub only activates scheduled workflows from the repository's default branch. This branch's schedule will therefore not become an active production schedule until the branch is promoted to the default branch.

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

The bot writes local state only after Telegram confirms a message. The scheduled workflow commits `data/runtime_state.json` back to the experimental branch. This prevents normal repeat notifications across successful runs. As with any remote messaging system, a hard runner termination between Telegram accepting a message and the next state commit can still cause a duplicate on a later run; Telegram and Git commits cannot be made one atomic transaction.

## Important data coverage limits

Competition/team mappings are deliberately not guessed. The current mapping audit had 15/15 selected teams matched, but only 20/30 configured competitions matched. Unmapped competitions remain ineligible unless a selected mapped club qualifies. AFC Champions League Elite and AFC Champions League Two were not confirmed as currently synced by BSD in the earlier provider checks.

The project is not yet production-active on the default branch. The current work remains on `design/modern-mixed-messages`; it does not change `main` or merge PR #2.
