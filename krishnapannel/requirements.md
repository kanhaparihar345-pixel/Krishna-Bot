# Requirements — Krishna OTP Panel

## Requested behavior
- Deliver a new hosted web app separate from the existing Krishna Bot and keep the supplied OTPanel HTML's visual style.
- Remove the initial Saved Accounts / New Account or add-panel/account flow; after sign-in, open directly to the main dashboard.
- Show the bot's configured Server One / Server Two-style sections and their available phone numbers.
- Include a user Profile section and the user's existing balance from the bot's MongoDB data.
- A number's `Check OTP` button opens that number's SMS box, fetching its messages on demand (no automatic/background OTP scanning).
- Every valid Check OTP action costs exactly 2 points, charged against that same Telegram user's bot balance.

## Authorization and data rules
- Use the existing bot Mongo database and collections; do not modify the bot repository for this separate panel.
- Authenticate through the bot's Telegram identity. A user may read/change only their own profile and balance; client-supplied user IDs are never trusted.
- Do not expose MongoDB credentials, Telegram bot token, Firebase URLs, or Firebase device keys to browser code.
- Apply the debit in an atomic MongoDB update with a ledger record and insufficient-balance guard. Replayed requests with the same action ID must not charge twice.
- Do not read SMS until the authenticated, valid number is resolved and the debit has succeeded or the exact action is recognized as a duplicate.
- Charge for the explicit check attempt even if its feed returns no SMS or fails after the debit; return the resulting balance and state this in the UI.

## Screen and interaction rules
- The direct post-login landing page is the dashboard; Profile is reachable from app navigation.
- Numbers are from the persisted bot server pool; hide numbers already marked used by that Telegram user.
- Each Check OTP click causes one Firebase read and displays the fetched messages in a focused message box. Never poll/auto-scan.
- The WebDev app has its own hosted project/runtime and does not touch the bot's runtime or files.

## Known integration boundary
The bot's open live number reservations (`user_active_number` and `user_multiple_numbers`) are held in process memory rather than the shared database. A separate web process can read the persisted pool and per-user usage history, but cannot safely mirror those transient live locks without changing the bot. The panel must not claim cross-process session-lock parity; bot repository changes remain out of scope unless explicitly requested later.
