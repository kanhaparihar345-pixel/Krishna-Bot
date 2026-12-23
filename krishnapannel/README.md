# Krishna Gift Panel

This is the simple website for the Krishna Bot: it shows only the logged-in user's balance and a gift-code claim form. Claiming happens here instead of in the bot, so the bot never hangs when many users claim at the same time. Balance is credited immediately on a successful claim.

## Run locally

Requirements: Node.js 20+ and pnpm 9+.

1. Install dependencies with `pnpm install`.
2. Copy `.env.example` to `.env` and enter the existing bot's `MONGODB_URI` and `TELEGRAM_BOT_TOKEN` locally. Never commit `.env`.
3. Start the app with `pnpm dev` and open `http://localhost:3000/`.

The Telegram Login Widget also requires the bot's login domain to be configured in BotFather for the domain where this app is hosted. The configured WebDev preview and deployment are managed separately from this repository copy.

## How claiming works

- The user opens the panel (from the bot's Claim Gift Code button when `KRISHNA_PANEL_URL` is set on the bot, or directly in a browser) and signs in with Telegram.
- The page shows the user's balance at the top and a gift-code input with a Claim button.
- `POST /api/gift/claim` validates the code against the bot's `gift_codes` document: expiry, reward, device-verification status, and audience (all / today's deposit / lifetime deposit / invite + deposit). Eligibility failures return the exact reason (`no_deposit`, `no_deposit_today`, `no_invite`, `no_invite_and_deposit`) so the page can show "aapne deposit nahi kiya hai" / "aapne refer nahi kiya hai".
- The claim itself is reserved with one guarded atomic update on the bot's `gift_codes` document (`$addToSet` on `claimed_by` plus a size check against `max_users`), then the wallet is credited with a pipeline update — no full-document rewrites, so concurrent claims cannot lose updates or double-credit. The bot reads the same `claimed_by` list, so bot-side checks stay consistent.
- Claim attempts are rate-limited per user (10 per minute).

## Bot side

Set `KRISHNA_PANEL_URL` (the deployed panel HTTPS URL) in the bot's environment. The Gift Mode "Claim Gift Code" button then opens this panel as a Telegram WebApp. When the variable is unset, the button keeps the old bot-side claim flow as a fallback.

## Checks

- `pnpm typecheck`
- `pnpm test`
- `pnpm build`

No production balance was changed by the automated tests.
