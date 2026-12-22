# Requirements — Krishna OTP Panel

## Requested behavior
- Deliver a new hosted web app separate from the existing Krishna Bot and keep the supplied OTPanel HTML's visual style.
- Remove the initial Saved Accounts / New Account or add-panel/account flow; after sign-in, open directly to the main dashboard.
- Show the bot's configured Server One / Server Two-style sections; validate candidates one by one on panel load and append only numbers that pass the live availability check.
- Include a user Profile section and the user's existing balance from the bot's MongoDB data.
- Tapping a verified number or its `Check OTP` action opens that number's SMS box; a separate copy control copies the number.
- Every valid Check OTP action costs exactly 2 points, charged against that same Telegram user's bot balance.
- The selected inbox remains stable, refreshes every five seconds for a fixed five-minute session, and does not restart its timer on refresh. Back/close must ask for confirmation before stopping the scan; do not scan all inboxes in the background.

## Authorization and data rules
- Use the existing bot Mongo database and collections; do not modify the bot repository for this separate panel.
- Authenticate through the bot's Telegram identity. A user may read/change only their own profile and balance; client-supplied user IDs are never trusted.
- Do not expose MongoDB credentials, Telegram bot token, Firebase URLs, or Firebase device keys to browser code.
- Apply the debit in an atomic MongoDB update with a ledger record and insufficient-balance guard. Replayed requests with the same action ID must not charge twice.
- Do not read SMS until the authenticated, valid number is resolved and the debit has succeeded or the exact action is recognized as a duplicate.
- Authorize free follow-up reads using a short-lived server-signed token bound to the signed-in user and selected device; the token must not expose Firebase connection credentials.
- Charge for the explicit check attempt even if its feed returns no SMS or fails after the debit; return the resulting balance and state this in the UI.

## Screen and interaction rules
- The direct post-login landing page is the dashboard; Profile is reachable from app navigation.
- Numbers are from the persisted bot server pool; hide numbers already marked used by that Telegram user.
- `Check OTP` displays messages in a focused box. Subsequent authorized refreshes update that same inbox every five seconds only while open, before the five-minute expiry, and while the page is visible. OTP-bearing messages have a copy button.
- The WebDev app has its own hosted project/runtime and does not touch the bot's runtime or files.

## Known integration boundary
The bot's open live number reservations (`user_active_number` and `user_multiple_numbers`) are held in process memory rather than the shared database. A separate web process can read the persisted pool and per-user usage history, but cannot safely mirror those transient live locks without changing the bot. The panel must not claim cross-process session-lock parity; bot repository changes remain out of scope unless explicitly requested later.
