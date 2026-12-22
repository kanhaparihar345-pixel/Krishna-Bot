# Krishna OTP Panel

This is the separate web application for the Krishna Bot number dashboard. It keeps Telegram sign-in, MongoDB reads/debits, and Firebase SMS reads in the server process; it does not modify the bot source. When the panel opens, it validates pool entries one at a time against the bot's Firebase client and messages nodes and adds only numbers that pass. Tap a verified number (or `Check OTP`) to open its stable live inbox; use the copy icon to copy the phone number.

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

A valid `Check OTP` request uses the bot's shared MongoDB balance rules. The selected inbox refreshes every five seconds for a fixed five-minute session; refreshes do not restart the timer. The back action and close control ask for confirmation before stopping the scan. Only messages with an extracted OTP are shown, with a copy button for the code. No production balance was changed by the automated tests.
