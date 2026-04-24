"""
Stock Alert System
------------------
Fetches stock prices every 5 minutes during US market hours and sends SMS alerts
via Twilio when a stock moves more than 2% from its opening price.

Every morning at 9am ET, GPT-4o picks the top 8 stocks likely to move big that day.
"""

import os
import json
import re
import logging
from datetime import datetime, date

import pytz
from dotenv import load_dotenv
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest, StockLatestTradeRequest
from alpaca.data.timeframe import TimeFrame
from openai import OpenAI
from twilio.rest import Client as TwilioClient
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

# ---------------------------------------------------------------------------
# Load environment variables from .env file
# ---------------------------------------------------------------------------
load_dotenv()

ALPACA_API_KEY    = os.getenv("ALPACA_API_KEY")
ALPACA_SECRET_KEY = os.getenv("ALPACA_SECRET_KEY")
OPENAI_API_KEY    = os.getenv("OPENAI_API_KEY")
TWILIO_ACCOUNT_SID  = os.getenv("TWILIO_ACCOUNT_SID")
TWILIO_AUTH_TOKEN   = os.getenv("TWILIO_AUTH_TOKEN")
TWILIO_FROM_NUMBER  = os.getenv("TWILIO_FROM_NUMBER")
TWILIO_TO_NUMBER    = os.getenv("TWILIO_TO_NUMBER")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Send an alert when a stock moves more than this percentage from its open
ALERT_THRESHOLD = 2.0

# Used when the AI morning pick fails
DEFAULT_WATCHLIST = ["AAPL", "NVDA", "TSLA", "MSFT", "AMD", "META", "AMZN", "SPY"]

# US Eastern timezone (handles both EST and EDT automatically)
ET = pytz.timezone("America/New_York")

# ---------------------------------------------------------------------------
# Mutable state (updated each trading day)
# ---------------------------------------------------------------------------

# Today's watchlist — populated at 9am by morning_pick_job()
current_watchlist: list[str] = DEFAULT_WATCHLIST.copy()

# Tracks alerts already sent today to avoid duplicate SMS messages.
# Key format: "{SYMBOL}_{date}_{up|down}"
alerts_sent_today: set[str] = set()

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# API clients
# ---------------------------------------------------------------------------
alpaca_client = StockHistoricalDataClient(ALPACA_API_KEY, ALPACA_SECRET_KEY)
openai_client = OpenAI(api_key=OPENAI_API_KEY)
twilio_client = TwilioClient(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)


# ---------------------------------------------------------------------------
# Core functions
# ---------------------------------------------------------------------------

def get_ai_stock_picks() -> list[str]:
    """
    Calls GPT-4o and asks it for the top 8 US stocks most likely to make big
    moves today based on news, earnings, and other catalysts.
    Returns a list of uppercase ticker symbols, or an empty list on failure.
    """
    today_str = date.today().strftime("%B %d, %Y")
    logger.info("Asking OpenAI for today's stock picks…")

    response = openai_client.chat.completions.create(
        model="gpt-4o",
        temperature=0.3,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a financial analyst. When asked for stock picks "
                    "respond ONLY with a valid JSON array of US ticker symbols."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Today is {today_str}. Based on recent news, earnings reports, "
                    "analyst upgrades/downgrades, and other market catalysts, what are "
                    "the top 8 US stocks most likely to make significant price moves "
                    "today? Return ONLY a JSON array of ticker symbols, "
                    'e.g. ["AAPL", "NVDA"]. No explanation — just the JSON array.'
                ),
            },
        ],
    )

    content = response.choices[0].message.content.strip()

    # Parse the JSON array out of the model's reply
    match = re.search(r"\[.*?\]", content, re.DOTALL)
    if not match:
        logger.warning("Could not find a JSON array in OpenAI response: %s", content)
        return []

    tickers = json.loads(match.group())
    tickers = [str(t).upper().strip() for t in tickers[:8]]
    logger.info("AI picked watchlist: %s", tickers)
    return tickers


def get_stock_prices(symbols: list[str]) -> dict[str, dict]:
    """
    Fetches today's opening price and latest trade price for each symbol via Alpaca.

    Returns:
        {
          "AAPL": {"open": 150.00, "current": 153.00, "pct_change": 2.00},
          ...
        }
    """
    results: dict[str, dict] = {}
    today = date.today()

    try:
        # Daily bar gives us the official opening price for today's session
        bars_response = alpaca_client.get_stock_bars(
            StockBarsRequest(
                symbol_or_symbols=symbols,
                timeframe=TimeFrame.Day,
                start=today,
                end=today,
            )
        )

        # Latest trade gives us the most recent transaction price
        latest_trades = alpaca_client.get_stock_latest_trade(
            StockLatestTradeRequest(symbol_or_symbols=symbols)
        )

        for symbol in symbols:
            bars = bars_response.data.get(symbol, [])
            trade = latest_trades.get(symbol)

            if not bars or not trade:
                logger.warning("No data available for %s — skipping", symbol)
                continue

            open_price    = bars[0].open
            current_price = trade.price
            pct_change    = ((current_price - open_price) / open_price) * 100

            results[symbol] = {
                "open":       open_price,
                "current":    current_price,
                "pct_change": pct_change,
            }

    except Exception as exc:
        logger.error("Error fetching stock prices: %s", exc)

    return results


def send_sms_alert(symbol: str, current: float, open_price: float, pct_change: float) -> None:
    """
    Sends an SMS via Twilio with the ticker, prices, and percentage change.
    """
    direction = "UP" if pct_change > 0 else "DOWN"
    body = (
        f"STOCK ALERT: {symbol} is {direction} {abs(pct_change):.2f}% from open\n"
        f"Open: ${open_price:.2f}  |  Current: ${current:.2f}"
    )

    try:
        twilio_client.messages.create(
            body=body,
            from_=TWILIO_FROM_NUMBER,
            to=TWILIO_TO_NUMBER,
        )
        logger.info("Alert sent for %s: %+.2f%%", symbol, pct_change)
    except Exception as exc:
        logger.error("Failed to send alert for %s: %s", symbol, exc)


# ---------------------------------------------------------------------------
# Scheduled jobs
# ---------------------------------------------------------------------------

def morning_pick_job() -> None:
    """
    Runs at 9:00am ET every weekday.
    Asks GPT-4o for today's watchlist and resets the daily alert tracker.
    Falls back to DEFAULT_WATCHLIST if the AI call fails.
    """
    global current_watchlist, alerts_sent_today

    # Clear yesterday's alerts so every stock starts fresh each trading day
    alerts_sent_today.clear()
    logger.info("Daily alert tracker reset.")

    try:
        picks = get_ai_stock_picks()
        current_watchlist = picks if picks else DEFAULT_WATCHLIST.copy()
    except Exception as exc:
        logger.error("Morning pick job failed (%s) — using default watchlist.", exc)
        current_watchlist = DEFAULT_WATCHLIST.copy()

    logger.info("Today's watchlist: %s", current_watchlist)


def check_prices_job() -> None:
    """
    Runs every 5 minutes between 9:00am–4:05pm ET on weekdays.
    The function itself gates on market hours (9:30am–4:00pm ET) so we never
    fire alerts outside of the trading session.
    """
    now = datetime.now(ET)

    # Market session: 9:30am – 4:00pm Eastern
    market_open  = now.replace(hour=9,  minute=30, second=0, microsecond=0)
    market_close = now.replace(hour=16, minute=0,  second=0, microsecond=0)

    if not (market_open <= now <= market_close):
        logger.debug("Outside market hours (%s), skipping check.", now.strftime("%H:%M"))
        return

    logger.info("Checking prices for: %s", current_watchlist)
    prices = get_stock_prices(current_watchlist)

    for symbol, data in prices.items():
        pct_change = data["pct_change"]
        direction  = "up" if pct_change > 0 else "down"

        # One alert per symbol per direction per day to avoid SMS spam
        alert_key = f"{symbol}_{date.today()}_{direction}"

        if abs(pct_change) >= ALERT_THRESHOLD and alert_key not in alerts_sent_today:
            send_sms_alert(symbol, data["current"], data["open"], pct_change)
            alerts_sent_today.add(alert_key)
        else:
            logger.info(
                "%s  $%.2f  (%+.2f%% from open)",
                symbol, data["current"], pct_change,
            )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    logger.info("Starting Stock Alert System…")
    logger.info("Default watchlist: %s", current_watchlist)

    scheduler = BlockingScheduler(timezone=ET)

    # Ask AI for today's picks every weekday morning at 9:00am ET
    scheduler.add_job(
        morning_pick_job,
        CronTrigger(hour=9, minute=0, day_of_week="mon-fri", timezone=ET),
        id="morning_pick",
        name="AI Morning Stock Picks",
    )

    # Check prices every 5 minutes; market-hours guard is inside the function
    scheduler.add_job(
        check_prices_job,
        CronTrigger(hour="9-16", minute="*/5", day_of_week="mon-fri", timezone=ET),
        id="price_check",
        name="Price Alert Check",
    )

    logger.info(
        "Scheduler running. Price checks every 5 min (9:30am–4pm ET). "
        "AI picks at 9:00am ET weekdays. Press Ctrl+C to stop."
    )

    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Scheduler stopped.")


if __name__ == "__main__":
    main()
