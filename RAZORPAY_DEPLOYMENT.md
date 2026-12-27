# Krishna Bot — Razorpay UPI deposits (VPS deployment)

यह integration मौजूदा Bot/Panel wallet (`krishna_otp_bot`, `users` document `_id=referral_data`, `data.users.<Telegram-ID>.balance`) में ही credit करता है। QR fixed-amount और single-use होता है। Port 8080 (Telegram bot) और 3000 (Panel) नहीं बदलते; webhook अलग port 8090 पर चलता है।

## पहले जरूरी provider setup

Razorpay Dashboard में QR Codes API/UPI QR सुविधा merchant account पर enabled होनी चाहिए। इस repository/environment से account-specific eligibility या live credentials verify नहीं किए जा सके; QR API account पर disabled हो तो Razorpay Support से enable करवाएँ। Test और live keys/secrets अलग-अलग रखें और `RAZORPAY_MODE` को सही mode से match करें। पहले test mode से पूरा flow सत्यापित करें।

Razorpay Dashboard के Webhooks में नीचे का endpoint जोड़ें और `qr_code.credited` event चुनें:

`https://pct-comprehensive-tale-hardcover.trycloudflare.com/api/razorpay/webhook`

उसी webhook configuration का signing secret VPS environment file में रखें। Cloudflare ingress/tunnel में इस exact path को `http://127.0.0.1:8090` पर route करें और existing hostname तथा बाकी routes को ज्यों-का-त्यों रखें। Path-specific rule को existing catch-all rule से पहले रखें। अगर current trycloudflare URL एक temporary quick tunnel है या वह अलग-अलग local ports पर path routing support नहीं करता, तो उसी hostname/tunnel configuration में routing उपलब्ध कराना जरूरी होगा; इस project ने आपके Cloudflare config/URL को modify नहीं किया है।

## VPS पर install और start

नीचे के commands उस VPS account `administrator` और project path `/home/administrator/Krishna-Bot` के लिए हैं। अलग account/path हो तो unit file में `User`, `Group` और `WorkingDirectory` को बदलें।

```bash
cd ~/Krishna-Bot
git pull origin master
python3 -m pip install -r requirements.txt
sudo install -d -o root -g root -m 700 /etc/krishna-bot
sudo install -o root -g root -m 600 /dev/null /etc/krishna-bot/razorpay.env
sudo nano /etc/krishna-bot/razorpay.env
```

`/etc/krishna-bot/razorpay.env` में values स्वयं भरें; इस file को Git repository में न बनाएँ:

```ini
MONGO_URI=<same MongoDB URI used by the running Telegram bot>
RAZORPAY_MODE=test
RAZORPAY_KEY_ID=<test key ID matching RAZORPAY_MODE>
RAZORPAY_KEY_SECRET=<test key secret matching RAZORPAY_MODE>
RAZORPAY_WEBHOOK_SECRET=<signing secret configured in Razorpay Dashboard>
BOT_TOKEN=<existing Telegram bot token; enables the post-credit user notice>
DEPOSIT_SERVER_PORT=8090
DEPOSIT_SERVER_HOST=0.0.0.0
```

Test सफल होने और live account enable होने के बाद **सभी Razorpay credentials और mode को साथ में** live values पर बदलें; test/live key mix न करें। `MONGO_URI` बिल्कुल उसी wallet database पर होना चाहिए जिसे Bot उपयोग करता है। इसे panel के `MONGODB_URI` से समान मानकर न चलें—दोनों deployed URIs को VPS पर स्वयं compare करें।

Service install/start करें:

```bash
sudo install -o root -g root -m 644 krishna-deposit.service /etc/systemd/system/krishna-deposit.service
sudo systemctl daemon-reload
sudo systemctl enable --now krishna-deposit.service
sudo systemctl status krishna-deposit.service --no-pager
sudo journalctl -u krishna-deposit.service -n 100 --no-pager
curl -fsS http://127.0.0.1:8090/healthz
```

`RAZORPAY_WEBHOOK_SECRET` या Mongo startup/ping configure न होने पर service start नहीं होगी; logs में secret values नहीं लिखे जाते। `BOT_TOKEN` optional है, लेकिन इसे जोड़ने पर webhook payment के बाद user को success notice तथा time deposit में Start Access button भेजता है। Firewall में port 8090 को public खोलने की जरूरत नहीं है जब Cloudflare tunnel उसी VPS के localhost तक पहुँचता है। Webhook endpoint पर केवल valid raw-body HMAC signature वाले requests process होते हैं।

## Deploy के बाद quick checks

1. Test-mode dashboard webhook में test-mode secret configure करें और Razorpay test payment करें।
2. Bot में Fast Deposit → Razorpay UPI चुनें, ₹ amount दें/चुनें, QR pay करें; webhook और Check Payment दोनों same payment को duplicate credit नहीं करने चाहिए।
3. Bot/Panel दोनों से existing balance देखें; time top-up के लिए payment pending access को auto-start नहीं करता—existing Start Access flow लागू रहता है।
4. Failures पर `sudo journalctl -u krishna-deposit.service -f` और bot logs देखें। Account-specific QR activation को dashboard/API response से अलग से confirm करें।
