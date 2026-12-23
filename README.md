# Trackmania PB Tracker

A personal Discord bot that monitors the official Fall 2026 campaign leaderboard for two players and posts a Discord message when either sets a faster personal best.

## How it runs

GitHub Actions runs `python tracker.py --once` every 30 minutes. The workflow stores the updated `pb_data.json` back in this repository so PB history survives between runs.

## Required secret

Add a repository Actions secret named `DISCORD_WEBHOOK_URL` containing the Discord webhook URL. Never put the webhook URL in source code or commit a `.env` file.

## Manual run

Use the **Actions** tab, select **Trackmania PB Tracker**, and choose **Run workflow**.

## Notes

- This project uses public Trackmania.io campaign leaderboard data.
- Initial searches are limited to the first 10,000 leaderboard positions.
- Players not found in that range are retried once every 24 hours to avoid repeatedly scanning the same pages.
