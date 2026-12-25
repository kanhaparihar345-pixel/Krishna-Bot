# Architecture — Krishna OTP Panel

## Product frame
A separate hosted Krishna Bot user panel, styled from the supplied `otpanel-rendered.html`. It skips the original Saved Accounts / New Account bootstrap screen. The first app screen after Telegram sign-in is the server and number dashboard; Profile is a first-class view.

## Design direction
- **Design Movement:** dark glassmorphism with restrained neon-blue operator-console cues, copied from the reference rather than substituting a new design system.
- **Core Principles:** familiar source UI; progressively reveal only verified numbers; clear per-action cost; SMS visible only after an explicit inbox request.
- **Color Philosophy:** preserve the reference’s near-black/navy base, cool pale text, muted blue borders, and vivid blue primary accent; green is reserved for availability and success.
- **Layout Paradigm:** compact top command bar, vertically stacked server sections and an overlay message box; collapse navigation and cards cleanly on mobile.
- **Signature Elements:** original `.glass-card` treatment, soft blue ambient glows, and reference typography/spacing.
- **Interaction Philosophy:** validate candidate numbers sequentially at panel load, append passing entries without refreshing/reordering the list, and open a persistent inbox when a verified number is tapped. Phone-number copying remains a separate action.
- **Animation:** reuse restrained glow/fade behavior from the supplied stylesheet; honor reduced-motion preferences; show a prominent five-minute countdown while the selected inbox refreshes every five seconds.
- **Typography System:** preserve the Inter-first sans-serif stack and small uppercase, letter-spaced eyebrow labels.
- **Brand Essence:** a quick, accountable OTP console for Krishna Bot users; direct, legible, controlled.
- **Brand Voice:** short operational copy: “Choose a server. Check a number.” and “Each OTP check costs 2 points.”
- **Wordmark & Logo:** Krishna monogram in a blue rounded device tile, paired with the wordmark; project icon is committed locally.
- **Signature Brand Color:** reference blue `#3b82f6`.

## Application structure
- React + Vite client under `client/`; Express/TypeScript API under `server/`; single managed runtime listener on WebDev port 3000, separate from the bot service/project.
- `server/db.ts` connects with the protected `MONGODB_URI` secret to the bot's `krishna_otp_bot` database. Read `users.referral_data` for the authenticated Telegram user's profile, balance, referral/access fields, and recent ledger; read `settings.bot_settings` for configured referral rewards. Read `servers.servers_config`, `servers.cached_device_pool`, and `user_otp_number_usage` for configured server pools and per-user exclusions.
- `server/telegram.ts` verifies the Telegram Login Widget HMAC using the protected `TELEGRAM_BOT_TOKEN`, issues a signed, HttpOnly cookie with `SameSite=None; Secure`, and never exposes either secret to the browser. All user-owned routes bind their identity to the verified cookie, not request parameters.
- `server/balance.ts` executes a single Mongo aggregation-pipeline update against the existing `referral_data` document. A sufficient-balance guard, deterministic request ID, and ledger event (`kind: check_otp`, `amount: -2`) ensure concurrency-safe, auditable, idempotent debits.
- `server/catalogue.ts` returns only configured pool metadata needed by the UI; Firebase URLs and device keys remain server-side. An opaque HMAC device token is resolved afresh from Mongo on every check.
- `POST /api/verify-number` resolves one candidate and makes one bounded (1.5-second) Firebase request to `clients/<key>.json`. Empty, null, unavailable, or confirmed-offline client nodes are rejected; there is no second retry or messages-node probe during number listing.
- `server/messages.ts` reads Firebase only on the server, orders and caps the response, and returns text fields only. Refresh results are filtered to extracted OTP-bearing messages; generic PIN/plain-code and informational SMS are suppressed. `POST /api/check-otp` returns a token bound to the authenticated user, selected device, and fixed session start. `POST /api/refresh-otp` validates that token, reads the same inbox, charges 2 points only when a fresh OTP-bearing message arrives, and cannot extend the original five-minute expiry. Delivered OTP metadata (number, service, OTP, and receive time; no SMS body) is deduplicated and stored in that user's existing `user_number_history` document, bounded to the bot's latest 1,000 entries.
- The client refreshes only the open inbox every five seconds, pauses while its tab is hidden, and stops after five minutes or confirmed cancellation. Browser/Telegram back and close actions ask before stopping the scan. Next Number switches to another verified number while replacing the active browser-history marker, and the panel never silently reloads its list or removes previously verified numbers.
- `GET /api/me`, `GET /api/otp-history`, `GET /api/servers`, `POST /api/verify-number`, `POST /api/check-otp`, `POST /api/refresh-otp`, `GET /api/auth/config`, `POST /api/auth/telegram`, `POST /api/auth/logout`, and `GET /api/health` are same-origin endpoints. Mutating browser calls require JSON and reject cross-site fetch metadata.

## Data and safety boundaries
- MongoDB collection/database names are fixed to the bot source: `krishna_otp_bot.users`, `krishna_otp_bot.settings`, `krishna_otp_bot.servers`, `krishna_otp_bot.user_otp_number_usage`, `krishna_otp_bot.user_data`, `krishna_otp_bot.gift_claims`, and the per-user `krishna_otp_bot.user_number_history` archive.
- `users.referral_data.data.users.<id>` keeps only profile, balance, deposit, referral and ledger data. Per-OTP billing state (generated OTP charge keys, manual charge keys, number counts) lives in `user_data` (one document per user, `_id` = user id), and gift-code claim receipts/history live in `gift_claims` (one document per user under `claims.<CODE>`). This keeps the shared `referral_data` document far below MongoDB's 16 MiB limit. The bot migrates legacy fields automatically at startup, or via `migrate_split_user_data.py`.
- No credentials, Firebase base URL, Firebase key, or Mongo document is serialized wholesale to the client.
- Available number candidates are derived from the bot's persisted `cached_device_pool` and exclude numbers this Telegram user has already used. The bot's live session reservations are in process memory, not in MongoDB; this standalone app therefore does not claim to mirror cross-process active reservations. Persisting/locking those sessions would require changing the bot, which is intentionally out of scope here.
- Inbox polling does not incur an additional debit for the same open session; a fresh OTP in a session triggers the existing atomic 2-point debit. The token expires five minutes after its original start, regardless of refreshes. Points/time invite links use the bot's `refp_<id>` / `reft_<id>` start payloads and configured reward amounts.
- Test coverage focuses on Telegram signature freshness/verification, SMS feed normalization, the fixed session expiry, single-probe availability, OTP history sanitization/deduplication/retention, and the atomic debit query/pipeline. Tests never mutate the shared production database.

## Source note
The visual stylesheet is extracted from the user-supplied HTML. Interface icons use the official Lucide React package; project source and ISC license: https://github.com/lucide-icons/lucide.
