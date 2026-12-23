"""Command line tracker for lists of stocks and their price history.

Accounts and portfolios are kept in one SQLite file. Prices come from Yahoo
Finance through the yfinance package, or from a small file of made-up prices
with ``--sample-prices``. A portfolio is a list of tickers and a date range. It
holds no share counts, so the program reports prices, not what you own.
"""

import argparse
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from getpass import getpass
from pathlib import Path

import pandas as pd

DB_PATH_VARIABLE = "PORTFOLIO_DB"
DEFAULT_DB_PATH = "portfolio.db"
SAMPLE_PRICES_PATH = Path(__file__).with_name("sample_prices.csv")

INTRADAY_INTERVALS = ["1m", "2m", "5m", "15m", "30m", "60m", "90m", "1h"]
INTERDAY_INTERVALS = ["1d", "5d", "1wk", "1mo", "3mo"]
MAX_INTRADAY_DAYS = 60
MAX_ONE_MINUTE_DAYS = 7
RESERVED_NAMES = {"back", "exit", "help", "?"}
DETAIL_ROWS = 10

SCRYPT_N = 2 ** 14
SCRYPT_R = 8
SCRYPT_P = 5

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    salt TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS portfolios (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    name TEXT NOT NULL COLLATE NOCASE,
    data_type TEXT NOT NULL CHECK (data_type IN ('intraday', 'interday')),
    start_date TEXT,
    end_date TEXT,
    period TEXT,
    interval_str TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_edited_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, name)
);
CREATE TABLE IF NOT EXISTS portfolio_stocks (
    portfolio_id INTEGER NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
    ticker TEXT NOT NULL,
    added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (portfolio_id, ticker)
);
"""


class PortfolioError(Exception):
    """A problem the user can read and act on."""


class PriceError(PortfolioError):
    """Prices could not be fetched."""


class GoBack(Exception):
    """The user typed 'back'."""


class ExitProgram(Exception):
    """The user typed 'exit' or closed the input."""


# ---------------------------------------------------------------- database


class Database:
    """One SQLite file with users, portfolios and their tickers."""

    def __init__(self, path=None):
        self.path = str(path or os.environ.get(DB_PATH_VARIABLE)
                        or DEFAULT_DB_PATH)
        with self.cursor() as cursor:
            cursor.executescript(SCHEMA)

    @contextmanager
    def cursor(self):
        """Yield a cursor; commit on success, roll back on any error."""
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            with connection:
                yield connection.cursor()
        finally:
            connection.close()


# ---------------------------------------------------------------- accounts


def validate_username(username):
    """Return the username in lower case, or raise ValueError."""
    if not re.fullmatch(r"[a-zA-Z0-9_]{3,30}", username or ""):
        raise ValueError(
            "Username must be 3-30 characters "
            "(letters, numbers, underscores only)")
    return username.lower()


def validate_password(password):
    """Return the password if it meets the rules, or raise ValueError."""
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters long")
    if not re.search(r"[A-Z]", password):
        raise ValueError("Password must contain at least one uppercase letter")
    if not re.search(r"[a-z]", password):
        raise ValueError("Password must contain at least one lowercase letter")
    if not re.search(r"\d", password):
        raise ValueError("Password must contain at least one number")
    return password


def hash_password(password, salt=None):
    """Return (hash, salt) as hex, using scrypt and a salt per user."""
    salt_bytes = bytes.fromhex(salt) if salt else secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt_bytes,
                            n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)
    return digest.hex(), salt_bytes.hex()


def verify_password(password, stored_hash, salt):
    """Check a password against its stored hash in constant time."""
    return hmac.compare_digest(hash_password(password, salt)[0], stored_hash)


def register_user(database, username, password):
    """Create an account. Raises ValueError or PortfolioError."""
    username = validate_username(username)
    password_hash, salt = hash_password(validate_password(password))
    try:
        with database.cursor() as cursor:
            cursor.execute(
                "INSERT INTO users (username, password_hash, salt) "
                "VALUES (?, ?, ?)", (username, password_hash, salt))
    except sqlite3.IntegrityError:
        raise PortfolioError(f"Username '{username}' already exists") from None
    return username


def login_user(database, username, password):
    """Return the user's id, or None when the name or password is wrong."""
    with database.cursor() as cursor:
        user = cursor.execute(
            "SELECT id, password_hash, salt FROM users WHERE username = ?",
            (username.lower(),)).fetchone()
    if user and verify_password(password, user["password_hash"], user["salt"]):
        return user["id"]
    return None


# -------------------------------------------------------------- input checks


def validate_ticker(ticker):
    """Return an upper case ticker such as AAPL or BRK-B."""
    ticker = (ticker or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{1,5}([.-][A-Z]{1,2})?", ticker):
        raise ValueError(
            f"Invalid ticker '{ticker}'. Use 1-5 letters, "
            "with an optional class such as BRK-B")
    return ticker


def parse_tickers(text):
    """Split 'aapl, msft,' into checked tickers without blanks or repeats."""
    tickers = [validate_ticker(part) for part in text.split(",")
               if part.strip()]
    if not tickers:
        raise ValueError("At least one ticker is required")
    return list(dict.fromkeys(tickers))


def validate_date(text):
    """Parse a YYYY-MM-DD date."""
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        raise ValueError(
            f"Invalid date '{text}'. Use YYYY-MM-DD") from None


def validate_date_range(start, end):
    """Check that a range runs forward and does not end in the future."""
    if start >= end:
        raise ValueError("Start date must be before end date")
    if end > date.today():
        raise ValueError("End date cannot be in the future")


def validate_interval(interval):
    """Return 'intraday' or 'interday' for a supported interval."""
    if interval in INTRADAY_INTERVALS:
        return "intraday"
    if interval in INTERDAY_INTERVALS:
        return "interday"
    valid = ", ".join(INTRADAY_INTERVALS + INTERDAY_INTERVALS)
    raise ValueError(f"Invalid interval '{interval}'. Valid: {valid}")


def validate_period(period, interval):
    """Check an intraday period: 1d to 60d, or up to 7d at one minute."""
    match = re.fullmatch(r"([1-9]\d{0,2})d", period)
    limit = MAX_ONE_MINUTE_DAYS if interval == "1m" else MAX_INTRADAY_DAYS
    if not match or int(match.group(1)) > limit:
        raise ValueError(
            f"Invalid period '{period}'. Use 1d to {limit}d for {interval}")
    return period


# ---------------------------------------------------------------- prices


class YahooPrices:
    """Prices from Yahoo Finance. Needs yfinance and an internet connection."""

    note = "Yahoo Finance, adjusted for splits and dividends"

    def fetch(self, tickers, interval, period=None, start=None, end=None):
        """Return {ticker: table}, every bar from start to end included."""
        try:
            import yfinance
        except ImportError:
            raise PriceError(
                "The yfinance package is not installed. Install it with "
                "'pip install yfinance', or start the program with "
                "--sample-prices to use made-up prices.") from None
        options = {"period": period}
        if period is None:
            # Yahoo leaves out the end date itself, so ask for one more day.
            options = {"start": start.isoformat(),
                       "end": (end + timedelta(days=1)).isoformat()}
        try:
            table = yfinance.download(
                tickers, interval=interval, group_by="ticker",
                auto_adjust=True, progress=False, **options)
        except Exception as error:
            raise PriceError(
                f"Yahoo Finance request failed: {error}") from error
        return split_by_ticker(table, tickers)


class SamplePrices:
    """Made-up daily prices from a CSV file, for tests and offline use."""

    note = "made-up sample prices, not real quotes"

    def __init__(self, path=SAMPLE_PRICES_PATH):
        self.table = pd.read_csv(path, parse_dates=["Date"])

    def fetch(self, tickers, interval, period=None, start=None, end=None):
        """Return {ticker: table} for the days that the file covers."""
        if interval != "1d":
            raise PriceError("Sample prices exist only for the 1d interval")
        days = self.table["Date"].dt.date
        table = self.table[(days >= start) & (days <= end)]
        return drop_unpriced({
            ticker: rows.drop(columns="Ticker").set_index("Date")
            for ticker, rows in table.groupby("Ticker") if ticker in tickers})


def split_by_ticker(table, tickers):
    """Turn a yfinance table, with one or two header levels, into tables."""
    if table is None or table.empty:
        return {}
    if not isinstance(table.columns, pd.MultiIndex):
        parts = {tickers[0]: table}
    else:
        level = 0 if tickers[0] in table.columns.get_level_values(0) else 1
        present = set(table.columns.get_level_values(level))
        parts = {ticker: table.xs(ticker, axis=1, level=level)
                 for ticker in tickers if ticker in present}
    return drop_unpriced(parts)


def drop_unpriced(parts):
    """Keep only bars with an open and a close above zero.

    A shared index leaves gaps where one stock did not trade, and a price of
    zero would turn a change into infinity.
    """
    parts = {ticker: part[(part["Open"] > 0) & (part["Close"] > 0)]
             for ticker, part in parts.items()}
    return {ticker: part for ticker, part in parts.items() if not part.empty}


def percent_change(first, last):
    """Return the change from first to last in percent."""
    return (last - first) / first * 100


# ---------------------------------------------------------------- portfolios


class PortfolioManager:
    """Reads and changes the portfolios of one signed-in user."""

    def __init__(self, database, user_id, prices):
        self.database = database
        self.user_id = user_id
        self.prices = prices

    def names(self):
        """Return this user's portfolio names, last edited first."""
        with self.database.cursor() as cursor:
            rows = cursor.execute(
                "SELECT name FROM portfolios WHERE user_id = ? "
                "ORDER BY last_edited_at DESC, id DESC",
                (self.user_id,)).fetchall()
        return [row["name"] for row in rows]

    def get(self, name):
        """Return one of this user's portfolios as a dictionary."""
        with self.database.cursor() as cursor:
            row = cursor.execute(
                "SELECT * FROM portfolios WHERE user_id = ? AND name = ?",
                (self.user_id, name)).fetchone()
            if row is None:
                raise PortfolioError(f"Portfolio '{name}' not found")
            stocks = cursor.execute(
                "SELECT ticker, added_at FROM portfolio_stocks "
                "WHERE portfolio_id = ? ORDER BY ticker",
                (row["id"],)).fetchall()
        portfolio = dict(row)
        for key in ("start_date", "end_date"):
            if portfolio[key]:
                portfolio[key] = date.fromisoformat(portfolio[key])
        portfolio["stocks"] = {stock["ticker"]: stock["added_at"]
                               for stock in stocks}
        return portfolio

    def fetch(self, portfolio, tickers=None):
        """Fetch prices for a portfolio, or for the given tickers."""
        return self.prices.fetch(
            tickers or list(portfolio["stocks"]), portfolio["interval_str"],
            period=portfolio["period"], start=portfolio["start_date"],
            end=portfolio["end_date"])

    def require_prices(self, portfolio, tickers):
        """Fetch prices and refuse tickers that have none."""
        data = self.fetch(portfolio, tickers)
        missing = [ticker for ticker in tickers if ticker not in data]
        if missing:
            raise PriceError("No prices found for: " + ", ".join(missing))
        return data

    def create(self, name, tickers, interval, period=None, start=None,
               end=None):
        """Save a portfolio once every ticker is known to have prices."""
        if not name or len(name) > 50 or name.lower() in RESERVED_NAMES:
            raise ValueError(
                "Portfolio name must be 1-50 characters and not a command")
        if name.lower() in [taken.lower() for taken in self.names()]:
            raise PortfolioError(f"You already have a portfolio '{name}'")
        data_type = validate_interval(interval)
        if data_type == "intraday":
            validate_period(period, interval)
            start = end = None
        else:
            validate_date_range(start, end)
            period = None
        portfolio = {"interval_str": interval, "period": period,
                     "start_date": start, "end_date": end}
        data = self.require_prices(portfolio, tickers)
        with self.database.cursor() as cursor:
            cursor.execute(
                "INSERT INTO portfolios (user_id, name, data_type, "
                "start_date, end_date, period, interval_str) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (self.user_id, name, data_type,
                 start.isoformat() if start else None,
                 end.isoformat() if end else None, period, interval))
            portfolio_id = cursor.lastrowid
            cursor.executemany(
                "INSERT INTO portfolio_stocks (portfolio_id, ticker) "
                "VALUES (?, ?)",
                [(portfolio_id, ticker) for ticker in tickers])
        return max(len(table) for table in data.values())

    def get_editable(self, name):
        """Return a portfolio, or refuse if it is an intraday one."""
        portfolio = self.get(name)
        if portfolio["data_type"] == "intraday":
            raise PortfolioError(
                "Intraday portfolios are read-only after creation")
        return portfolio

    @staticmethod
    def touch(cursor, portfolio_id):
        """Record that a portfolio was changed just now."""
        cursor.execute(
            "UPDATE portfolios SET last_edited_at = CURRENT_TIMESTAMP "
            "WHERE id = ?", (portfolio_id,))

    def add_stocks(self, name, tickers):
        """Add tickers that have prices. Returns (added, already there)."""
        portfolio = self.get_editable(name)
        new = [ticker for ticker in tickers
               if ticker not in portfolio["stocks"]]
        if new:
            self.require_prices(portfolio, new)
            with self.database.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO portfolio_stocks (portfolio_id, ticker) "
                    "VALUES (?, ?)",
                    [(portfolio["id"], ticker) for ticker in new])
                self.touch(cursor, portfolio["id"])
        return new, [ticker for ticker in tickers if ticker not in new]

    def remove_stocks(self, name, tickers):
        """Remove tickers. Returns (removed, not in the portfolio)."""
        portfolio = self.get_editable(name)
        found = [ticker for ticker in tickers if ticker in portfolio["stocks"]]
        if found:
            with self.database.cursor() as cursor:
                cursor.executemany(
                    "DELETE FROM portfolio_stocks "
                    "WHERE portfolio_id = ? AND ticker = ?",
                    [(portfolio["id"], ticker) for ticker in found])
                self.touch(cursor, portfolio["id"])
        return found, [ticker for ticker in tickers if ticker not in found]

    def update_dates(self, name, start, end):
        """Change the date range of an interday portfolio."""
        portfolio = self.get_editable(name)
        validate_date_range(start, end)
        if portfolio["stocks"]:
            changed = {**portfolio, "start_date": start, "end_date": end}
            self.require_prices(changed, list(portfolio["stocks"]))
        with self.database.cursor() as cursor:
            cursor.execute(
                "UPDATE portfolios SET start_date = ?, end_date = ? "
                "WHERE id = ?",
                (start.isoformat(), end.isoformat(), portfolio["id"]))
            self.touch(cursor, portfolio["id"])


# ---------------------------------------------------------------- display


def describe_range(portfolio):
    """Return the period or date range as text."""
    if portfolio["data_type"] == "intraday":
        return f"Period: {portfolio['period']}"
    return (f"Date Range: {portfolio['start_date']} to "
            f"{portfolio['end_date']}")


def format_stamp(stamp):
    """Show a bar's date, with time and time zone where it has them.

    Yahoo gives intraday bars in UTC in some versions of yfinance and in New
    York time in others, so the zone has to be on the screen.
    """
    if stamp.hour or stamp.minute:
        return stamp.strftime("%Y-%m-%d %H:%M %Z").rstrip()
    return stamp.strftime("%Y-%m-%d")


def show_portfolio(portfolio):
    """Print the settings and tickers of a portfolio."""
    read_only = "Yes" if portfolio["data_type"] == "intraday" else "No"
    print("\n" + "=" * 60)
    print(f"         PORTFOLIO: {portfolio['name'].upper()}")
    print("=" * 60)
    print(f"Type: {portfolio['data_type'].upper()} | "
          f"Interval: {portfolio['interval_str']}")
    print(describe_range(portfolio))
    print(f"Read-only: {read_only}")
    print(f"\nCurrent Holdings ({len(portfolio['stocks'])} stocks):")
    print("  " + (", ".join(portfolio["stocks"]) or "No stocks in portfolio"))
    print("=" * 60)


def show_information(portfolio):
    """Print when a portfolio and each of its tickers were added."""
    print("\n" + "=" * 60)
    print(f"Portfolio Name: {portfolio['name']}")
    print(f"Created: {portfolio['created_at']} UTC")
    print(f"Last Modified: {portfolio['last_edited_at']} UTC")
    print(f"Interval: {portfolio['interval_str']}")
    print(describe_range(portfolio))
    print("-" * 60)
    print(f"{'Ticker':<10}{'Added':<12}")
    for ticker, added_at in portfolio["stocks"].items():
        print(f"{ticker:<10}{added_at[:10]:<12}")
    if not portfolio["stocks"]:
        print("No stocks in portfolio")
    print("=" * 60)


def show_prices(data, portfolio, note):
    """Print a price summary for every ticker over the whole range."""
    print("\nPortfolio Data Summary:")
    print(f"Prices: {note}")
    print("=" * 60)
    for ticker in portfolio["stocks"]:
        if ticker not in data:
            print(f"\n{ticker}: no prices found")
            continue
        table = data[ticker]
        change = percent_change(table["Close"].iloc[0],
                                table["Close"].iloc[-1])
        print(f"\n{ticker}:")
        print(f"  Latest Close: ${table['Close'].iloc[-1]:,.2f}")
        print(f"  High: ${table['High'].max():,.2f}")
        print(f"  Low: ${table['Low'].min():,.2f}")
        print(f"  Avg Volume: {table['Volume'].mean():,.0f}")
        print(f"  Change, first to last close: {change:+.2f}%")
        print(f"  Data: {len(table)} bars, {format_stamp(table.index[0])} "
              f"to {format_stamp(table.index[-1])}")


def show_detail(table):
    """Print the last few bars of one ticker."""
    recent = table.tail(DETAIL_ROWS)
    header = (f"{'Date':<21}{'Open':>10}{'High':>10}{'Low':>10}{'Close':>10}"
              f"{'Volume':>14}{'Open to close':>15}")
    print(f"\nLast {len(recent)} bars:")
    print(header)
    print("-" * len(header))
    for stamp, row in recent.iterrows():
        change = percent_change(row["Open"], row["Close"])
        print(f"{format_stamp(stamp):<21}{row['Open']:>10,.2f}"
              f"{row['High']:>10,.2f}{row['Low']:>10,.2f}"
              f"{row['Close']:>10,.2f}{row['Volume']:>14,.0f}"
              f"{change:>+14.2f}%")


# ---------------------------------------------------------------- menus


HELP_TEXTS = {
    "main": """
PORTFOLIO MANAGER HELP
  help or ?  show help at any prompt
  back       return to the previous menu
  exit       leave the program

  Interday portfolios: daily to quarterly bars, any past date range. You can
  add and remove stocks and change the dates later.
  Intraday portfolios: 1 minute to 1 hour bars, the last 60 days at most.
  They are read-only after creation.
""",
    "create": """
CREATING A PORTFOLIO
  1. Name: 1-50 characters
  2. Tickers, separated by commas: AAPL, MSFT, BRK-B
  3. Interval
     Intraday: 1m, 2m, 5m, 15m, 30m, 1h
     Interday: 1d, 5d, 1wk, 1mo, 3mo
  4. Time range
     Intraday: a period from 1d to 60d (1d to 7d at the 1m interval)
     Interday: start and end dates, YYYY-MM-DD, both included
""",
}


def ask(prompt, help_topic="main"):
    """Read one answer, acting on help, back and exit."""
    while True:
        try:
            answer = input(prompt).strip()
        except EOFError:
            raise ExitProgram from None
        command = answer.lower()
        if command in ("help", "?"):
            print(HELP_TEXTS[help_topic])
        elif command == "back":
            raise GoBack
        elif command == "exit":
            raise ExitProgram
        else:
            return answer


def ask_until_valid(prompt, check, help_topic="create"):
    """Ask again until check(answer) stops raising ValueError."""
    while True:
        try:
            return check(ask(prompt, help_topic))
        except ValueError as error:
            print(error)


def ask_password(prompt):
    """Read a password without showing it."""
    try:
        return getpass(prompt)
    except EOFError:
        raise ExitProgram from None


def check_name(name):
    """Refuse an empty portfolio name."""
    if not name:
        raise ValueError("Portfolio name cannot be empty")
    return name


def ask_dates():
    """Ask for a start and an end date."""
    start = ask_until_valid("Enter start date (YYYY-MM-DD) or 'help': ",
                            validate_date)
    end = ask_until_valid(
        "Enter end date (YYYY-MM-DD) or press Enter for today: ",
        lambda text: validate_date(text) if text else date.today())
    return start, end


def create_flow(manager):
    """Ask for the details of a new portfolio and save it."""
    name = ask_until_valid("\nEnter portfolio name (or 'help'): ", check_name)
    tickers = ask_until_valid(
        "Enter ticker(s) separated by commas (or 'help'): ", parse_tickers)
    print("\nIntraday: 1m, 2m, 5m, 15m, 30m, 1h")
    print("Interday: 1d, 5d, 1wk, 1mo, 3mo")

    def check_interval(text):
        validate_interval(text.lower())
        return text.lower()

    interval = ask_until_valid("Enter interval (or 'help'): ", check_interval)
    period = start = end = None
    if validate_interval(interval) == "intraday":
        period = ask_until_valid(
            "Enter period, such as 5d (or 'help'): ",
            lambda text: validate_period(text.lower(), interval))
    else:
        start, end = ask_dates()
        validate_date_range(start, end)
    print("\nFetching prices...")
    bars = manager.create(name, tickers, interval, period, start, end)
    print(f"Portfolio '{name}' created with {len(tickers)} stock(s), "
          f"{bars} bars of prices")


def list_flow(manager):
    """Print the user's portfolios."""
    names = manager.names()
    if not names:
        print("No portfolios found")
        return
    print("\nYour Portfolios:")
    for number, name in enumerate(names, 1):
        print(f"[{number}] {name}")


def prices_flow(manager, name):
    """Show prices, then one ticker in detail if wanted."""
    portfolio = manager.get(name)
    if not portfolio["stocks"]:
        print("Portfolio has no stocks")
        return
    data = manager.fetch(portfolio)
    show_prices(data, portfolio, manager.prices.note)
    if data and ask("\nView recent bars? (y/n): ").lower() == "y":
        ticker = next(iter(data))
        if len(data) > 1:
            ticker = ask(f"Enter ticker ({', '.join(data)}): ").upper()
        if ticker in data:
            show_detail(data[ticker])
        else:
            print(f"{ticker} has no prices here")


def report_stocks(done, done_word, skipped, skipped_word):
    """Print what happened to each ticker."""
    for ticker in done:
        print(f"{done_word} {ticker}")
    for ticker in skipped:
        print(f"{ticker} {skipped_word}")


def manage_flow(manager):
    """Pick a portfolio, then view or change it until the user goes back."""
    list_flow(manager)
    if not manager.names():
        return
    name = ask("\nEnter portfolio name to manage (or 'back'): ")
    show_portfolio(manager.get(name))
    while True:
        print(f"\n--- Managing: {name} ---")
        print("1. View prices")
        print("2. Add stocks")
        print("3. Remove stocks")
        print("4. Update date range (interday only)")
        print("5. Portfolio information")
        print("0. Back")
        choice = ask("\nEnter choice (0-5): ")
        if choice == "0":
            return
        try:
            manage_choice(manager, name, choice)
        except GoBack:
            continue
        except (PortfolioError, ValueError) as error:
            print(error)


def manage_choice(manager, name, choice):
    """Run one choice from the management menu."""
    if choice == "1":
        prices_flow(manager, name)
    elif choice == "2":
        manager.get_editable(name)
        tickers = parse_tickers(ask("Enter ticker(s) to add: ", "create"))
        added, already = manager.add_stocks(name, tickers)
        report_stocks(added, "Added", already, "already in portfolio")
        show_portfolio(manager.get(name))
    elif choice == "3":
        manager.get_editable(name)
        tickers = parse_tickers(ask("Enter ticker(s) to remove: ", "create"))
        removed, missing = manager.remove_stocks(name, tickers)
        report_stocks(removed, "Removed", missing, "not in portfolio")
        show_portfolio(manager.get(name))
    elif choice == "4":
        manager.get_editable(name)
        manager.update_dates(name, *ask_dates())
        show_portfolio(manager.get(name))
    elif choice == "5":
        show_information(manager.get(name))
    else:
        print("Invalid choice. Please enter 0-5.")


def register_flow(database):
    """Ask for a new username and password."""
    print("\nPasswords need 8 or more characters with an uppercase letter,")
    print("a lowercase letter and a number.")
    username = ask("\nChoose username: ")
    password = ask_password("Choose password: ")
    if ask_password("Confirm password: ") != password:
        print("Passwords don't match")
        return
    username = register_user(database, username, password)
    print(f"User '{username}' registered. You can log in now.")


def login_flow(database):
    """Show the first menu until someone logs in. Returns the user id."""
    while True:
        print("\n1. Login")
        print("2. Register")
        print("0. Exit")
        try:
            choice = ask("\nChoose an option (0-2, or 'help'): ")
            if choice == "0":
                raise ExitProgram
            if choice == "1":
                username = ask("Username: ")
                password = ask_password("Password: ")
                user_id = login_user(database, username, password)
                if user_id is not None:
                    print(f"Welcome back, {username.lower()}!")
                    return user_id
                print("Invalid username or password")
            elif choice == "2":
                register_flow(database)
            else:
                print("Invalid choice")
        except GoBack:
            continue
        except (PortfolioError, ValueError) as error:
            print(error)


def main_menu(manager):
    """Show the main menu until the user logs out."""
    while True:
        print("\n--- Portfolio Manager ---")
        print("1. Create new portfolio")
        print("2. View all portfolios")
        print("3. Select and manage portfolio")
        print("0. Logout")
        try:
            choice = ask("\nEnter choice (0-3, or 'help'): ")
            if choice == "0":
                print("Logged out")
                return
            if choice == "1":
                create_flow(manager)
            elif choice == "2":
                list_flow(manager)
            elif choice == "3":
                manage_flow(manager)
            else:
                print("Invalid choice. Please enter 0-3 or 'help'.")
        except GoBack:
            continue
        except (PortfolioError, ValueError) as error:
            print(error)


def run(database, prices):
    """Run the program on a database and a price source."""
    print("Portfolio Manager")
    print("=" * 60)
    try:
        while True:
            user_id = login_flow(database)
            main_menu(PortfolioManager(database, user_id, prices))
    except (ExitProgram, KeyboardInterrupt):
        print("\nGoodbye!")
    except sqlite3.Error as error:
        raise SystemExit(f"Database error: {error}")


def main():
    """Read the command line and start the program."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--sample-prices", action="store_true",
        help="use made-up prices (ACME, BOLT, CORK) instead of the internet")
    arguments = parser.parse_args()
    prices = SamplePrices() if arguments.sample_prices else YahooPrices()
    try:
        database = Database()
    except sqlite3.Error as error:
        raise SystemExit(f"Could not open the database file: {error}")
    run(database, prices)


if __name__ == "__main__":
    main()
