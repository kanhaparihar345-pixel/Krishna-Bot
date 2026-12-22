# Architecture — Krishna OTP Panel

## Product frame
A separate hosted Krishna Bot user panel, styled from the supplied `otpanel-rendered.html`. It deliberately skips the original Saved Accounts / New Account bootstrap screen. The first app screen after Telegram sign-in is the server and number dashboard; Profile is a first-class view.

## Design direction
- **Design Movement:** dark glassmorphism with restrained neon-blue operator-console cues, copied from the reference rather than substituting a new design system.
- **Core Principles:** familiar source UI; immediate access to the number pool; clear per-action cost; SMS visible only after an explicit paid request.
- **Color Philosophy:** preserve the reference’s near-black/navy base, cool pale text, muted blue borders, and vivid blue primary accent; green is reserved for availability and success.
- **Layout Paradigm:** compact top command bar, narrow navigation rail on wide screens, vertically stacked server sections and an overlay message box; collapse navigation and cards cleanly on mobile.
- **Signature Elements:** original `.glass-card` treatment, soft blue ambient glows, and reference typography/spacing.
- **Interaction Philosophy:** no account-add or panel-selection gate. Tapping a phone number copies it; clicking `Check OTP` debits 2 points once and opens a live inbox for that selected number.
- **Animation:** reuse restrained glow/fade behavior from the supplied stylesheet; honor reduced-motion preferences; the live status pulse indicates a scan that refreshes every six seconds while its inbox remains open.
- **Typography System:** preserve the reference’s Inter-first sans-serif stack and small uppercase, letter-spaced eyebrow labels.
- **Brand Essence:** a quick, accountable OTP console for Krishna Bot users; direct, legible, controlled.
- **Brand Voice:** short operational copy: “Choose a server. Check a number.” and “Each OTP check costs 2 points.”
- **Wordmark & Logo:** Krishna monogram in a blue rounded device tile, paired with the wordmark; project icon is committed locally.
- **Signature Brand Color:** reference blue `#3b82f6`.

## Application structure
- React + Vite client under `client/`; Express/TypeScript API under `server/`; single managed runtime listener on WebDev port 3000, separate from the bot service/project.
- `server/db.ts` connects with the protected `MONGODB_URI` secret to the bot's `krishna_otp_bot` database. Read `users.referral_data` for the authenticated Telegram user's `data.users.<id>.balance`; read `servers.servers_config`, `servers.cached_device_pool`, and `user_otp_number_usage` for configured server pools and per-user exclusions.
- `server/telegram.ts` verifies the Telegram Login Widget HMAC using the protected `TELEGRAM_BOT_TOKEN`, issues a signed, HttpOnly cookie with `SameSite=None; Secure`, and never exposes either secret to the browser. All user-owned routes bind their identity to the verified cookie, not request parameters.
- `server/balance.ts` executes a single Mongo aggregation-pipeline update against the existing `referral_data` document. A sufficient-balance guard, deterministic request ID, and ledger event (`kind: check_otp`, `amount: -2`) ensure concurrency-safe, auditable, idempotent debits.
- `server/catalogue.ts` returns only configured pool metadata needed by the UI; Firebase URLs and device keys remain server-side. An opaque HMAC device token is resolved afresh from Mongo on every check.
- `server/messages.ts` reads Firebase only on the server, orders and caps the response, and returns text fields only. The initial `POST /api/check-otp` charges exactly 2 points and returns a short-lived token bound to the authenticated user and selected device. `POST /api/refresh-otp` validates that token, reads the same inbox without another debit, and renews the token while the live scan remains active.
- The client refreshes only the open inbox every six seconds, pauses while its tab is hidden, and stops when the modal closes. It does not scan all numbers in the background. Firebase URLs and keys never enter browser code.
- `GET /api/me`, `GET /api/servers`, `POST /api/check-otp`, `POST /api/refresh-otp`, `GET /api/auth/config`, `POST /api/auth/telegram`, `POST /api/auth/logout`, and `GET /api/health` are same-origin endpoints. Mutating browser calls require JSON and reject cross-site fetch metadata.

## Data and safety boundaries
- MongoDB collection/database names are fixed to the bot source: `krishna_otp_bot.users`, `krishna_otp_bot.servers`, and `krishna_otp_bot.user_otp_number_usage`.
- No credentials, Firebase base URL, Firebase key, or Mongo document is serialized wholesale to the client.
- Available numbers are derived from the bot's persisted `cached_device_pool` and exclude numbers this Telegram user has already used. The bot's live session reservations are in process memory, not in MongoDB; this standalone app therefore does not claim to mirror cross-process active reservations. Persisting/locking those sessions would require changing the bot, which is intentionally out of scope here.
- Each valid `Check OTP` attempt is charged even when the Firebase feed is empty or unavailable; the fee is for that explicit action. Insufficient balance stops the read. A network failure after debit returns the updated balance and a clear charged-status error. Authorized six-second refreshes of the same open inbox do not incur further charges.
- Test coverage focuses on Telegram signature freshness/verification, SMS feed normalization, and the atomic debit query/pipeline. Tests never mutate the shared production database.

## Source note
The visual stylesheet is extracted from the user-supplied HTML. Interface icons use the official Lucide React package; project source and ISC license: https://github.com/lucide-icons/lucide.
