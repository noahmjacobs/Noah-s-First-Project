# Stock Alert System

A Python background worker that monitors a watchlist of stocks during US market
hours and texts you when any stock moves more than 2% from its opening price.

Every morning at 9am ET, GPT-4o selects the top 8 stocks most likely to make big
moves that day based on news and earnings. That list becomes the watchlist for the
trading session.

---

## How it works

| Time | Action |
|------|--------|
| 9:00am ET (weekdays) | Calls GPT-4o for today's 8 best picks |
| Every 5 min, 9:30am–4pm ET | Fetches open & current price via Alpaca |
| On ≥ 2% move from open | Sends SMS via Twilio with ticker, prices, and % change |

If the AI pick fails for any reason, the system falls back to:
`AAPL, NVDA, TSLA, MSFT, AMD, META, AMZN, SPY`

---

## Setup

### 1. Clone and install dependencies

```bash
git clone <your-repo-url>
cd stock-alert-system
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Configure API keys

Copy the example env file and fill in your credentials:

```bash
cp .env.example .env
```

Open `.env` and replace each placeholder with your real keys:

| Variable | Where to get it |
|----------|----------------|
| `ALPACA_API_KEY` / `ALPACA_SECRET_KEY` | [alpaca.markets](https://alpaca.markets) → Paper Trading → API Keys |
| `OPENAI_API_KEY` | [platform.openai.com/api-keys](https://platform.openai.com/api-keys) |
| `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN` | [twilio.com/console](https://www.twilio.com/console) |
| `TWILIO_FROM_NUMBER` | Your Twilio phone number (must be SMS-capable) |
| `TWILIO_TO_NUMBER` | Your personal phone number |

### 3. Run locally

```bash
python main.py
```

The scheduler starts immediately. It will log price checks every 5 minutes
during market hours and print any alerts to the console as well as sending SMS.

---

## Deploy to Railway

[Railway](https://railway.app) is a simple cloud platform that can run this
worker 24/7 for free (within their hobby tier limits).

### Steps

1. **Create a Railway account** at [railway.app](https://railway.app) and install
   the Railway CLI:

   ```bash
   npm install -g @railway/cli
   railway login
   ```

2. **Create a new project** from your repo:

   ```bash
   railway init
   ```

   Select "Empty project" when prompted.

3. **Set environment variables** in the Railway dashboard:

   Go to your project → **Variables** tab and add every key from `.env.example`
   with your real values. Railway injects these at runtime so your `.env` file
   is never needed in production.

4. **Deploy**:

   ```bash
   railway up
   ```

   Railway detects the `Procfile` and runs `python main.py` as a **worker**
   (not a web server), which is exactly what this project needs.

5. **Monitor logs**:

   ```bash
   railway logs
   ```

   You should see the scheduler start and price-check logs every 5 minutes
   during market hours.

### Notes

- The worker runs continuously. Railway's hobby plan includes enough free
  compute hours for a 24/7 worker.
- Railway automatically restarts the worker if it crashes.
- If you redeploy, Railway performs a zero-downtime swap so you won't miss alerts.

---

## Project structure

```
.
├── main.py           # All application logic and scheduler
├── requirements.txt  # Python dependencies
├── Procfile          # Tells Railway how to start the worker
├── .env.example      # Template — copy to .env and fill in keys
├── .gitignore        # Excludes .env and __pycache__ from git
└── README.md
```

---

## Customisation

| What | Where in `main.py` |
|------|--------------------|
| Alert threshold (default 2%) | `ALERT_THRESHOLD` constant |
| Fallback watchlist | `DEFAULT_WATCHLIST` constant |
| Check frequency | `CronTrigger` in `main()` |
| AI model | `model=` argument in `get_ai_stock_picks()` |
