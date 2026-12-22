# Krishna OTP Panel

This is the separate web application for the Krishna Bot number dashboard. It keeps Telegram sign-in, MongoDB reads/debits, and Firebase SMS reads in the server process; it does not modify the bot source. Tap a number to copy it, then choose `Check OTP` to start a live scan of that inbox while it remains open.

## Run locally

Requirements: Node.js 20+ and pnpm 9+.

1. Install dependencies with `pnpm install`.
2. Copy `.env.example` to `.env` and enter the existing bot's `MONGODB_URI` and `TELEGRAM_BOT_TOKEN` locally. Never commit `.env`.
3. Start the app with `pnpm dev` and open `http://localhost:3000/`.

The Telegram Login Widget also requires the bot's login domain to be configured in BotFather for the domain where this app is hosted. The configured WebDev preview and deployment are managed separately from this repository copy.

## Checks

- `pnpm typecheck`
- `pnpm test`
- `pnpm build`

A valid `Check OTP` request charges 2 points through the bot's shared MongoDB ledger. The selected inbox refreshes every six seconds without an additional charge; closing it stops refreshes. No production balance was changed by the automated tests.
