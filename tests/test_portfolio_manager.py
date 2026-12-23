"""Tests for the portfolio manager. They use a temporary database file and
fixed prices, so they need no server and no internet connection."""

import builtins
import sys
import types
from datetime import date, timedelta

import pandas as pd
import pytest

import portfolio_manager_refactored as pm

GOOD_PASSWORD = "Sample123"
START = date(2025, 1, 2)
END = date(2025, 3, 31)


class FixedPrices:
    """Prices that rise by 1 a day from 100 for every known ticker."""

    note = "fixed test prices"

    def __init__(self, known=("AAA", "BBB", "CCC", "BRK-B")):
        self.known = known

    def fetch(self, tickers, interval, period=None, start=None, end=None):
        index = pd.bdate_range(start or START, end or END)
        close = pd.Series([100.0 + n for n in range(len(index))], index)
        table = pd.DataFrame({"Open": close - 1, "High": close + 1,
                              "Low": close - 2, "Close": close,
                              "Volume": 1000})
        return {ticker: table for ticker in tickers if ticker in self.known}


@pytest.fixture
def database(tmp_path):
    return pm.Database(tmp_path / "test.db")


@pytest.fixture
def manager(database):
    pm.register_user(database, "ann", GOOD_PASSWORD)
    user_id = pm.login_user(database, "ann", GOOD_PASSWORD)
    return pm.PortfolioManager(database, user_id, FixedPrices())


@pytest.fixture
def tech(manager):
    manager.create("tech", ["AAA", "BBB"], "1d", start=START, end=END)
    return manager


def type_answers(monkeypatch, answers, passwords=()):
    """Feed scripted answers to input() and getpass()."""
    answers, passwords = iter(answers), iter(passwords)

    def fake_input(prompt=""):
        print(prompt, end="")
        try:
            answer = next(answers)
        except StopIteration:
            raise EOFError from None
        print(answer)
        return answer

    monkeypatch.setattr(builtins, "input", fake_input)
    monkeypatch.setattr(pm, "getpass", lambda prompt="": next(passwords))


# accounts


def test_password_is_salted_and_checked(database):
    pm.register_user(database, "ann", GOOD_PASSWORD)
    pm.register_user(database, "bob", GOOD_PASSWORD)
    with database.cursor() as cursor:
        rows = cursor.execute("SELECT * FROM users").fetchall()
    assert rows[0]["password_hash"] != rows[1]["password_hash"]
    assert all(GOOD_PASSWORD not in str(tuple(row)) for row in rows)
    assert pm.login_user(database, "ANN", GOOD_PASSWORD) == rows[0]["id"]
    assert pm.login_user(database, "ann", "Wrong1234") is None
    assert pm.login_user(database, "nobody", GOOD_PASSWORD) is None


@pytest.mark.parametrize("name, password", [
    ("al", GOOD_PASSWORD), ("ann\n", GOOD_PASSWORD), ("a b c", GOOD_PASSWORD),
    ("ann", "Short1"), ("ann", "nouppercase1"), ("ann", "NOLOWERCASE1"),
    ("ann", "NoNumbersHere")])
def test_bad_accounts_are_refused(database, name, password):
    with pytest.raises(ValueError):
        pm.register_user(database, name, password)


def test_username_can_be_taken_once(database):
    pm.register_user(database, "ann", GOOD_PASSWORD)
    with pytest.raises(pm.PortfolioError, match="already exists"):
        pm.register_user(database, "Ann", GOOD_PASSWORD)


def test_database_file_can_be_reopened(database, monkeypatch):
    pm.register_user(database, "ann", GOOD_PASSWORD)
    monkeypatch.setenv(pm.DB_PATH_VARIABLE, database.path)
    assert pm.login_user(pm.Database(), "ann", GOOD_PASSWORD)


# input checks


def test_ticker_list_drops_blanks_and_repeats():
    assert pm.parse_tickers("aaa, bbb,, AAA, brk-b,") == [
        "AAA", "BBB", "BRK-B"]
    for text in ("", " , ", "TOOLONG", "A1", "AAA;DROP"):
        with pytest.raises(ValueError):
            pm.parse_tickers(text)


@pytest.mark.parametrize("period, interval, valid", [
    ("1d", "1h", True), ("60d", "1h", True), ("61d", "1h", False),
    ("0d", "1h", False), ("max", "1h", False), ("10y", "1h", False),
    ("7d", "1m", True), ("8d", "1m", False)])
def test_intraday_period_limit(period, interval, valid):
    if valid:
        assert pm.validate_period(period, interval) == period
    else:
        with pytest.raises(ValueError):
            pm.validate_period(period, interval)


def test_date_range_rules():
    today = date.today()
    pm.validate_date_range(today - timedelta(days=1), today)
    with pytest.raises(ValueError, match="future"):
        pm.validate_date_range(today, today + timedelta(days=1))
    with pytest.raises(ValueError, match="before"):
        pm.validate_date_range(today, today)
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        pm.validate_date("2025-02-30")


# portfolios


def test_failed_price_lookup_saves_nothing(manager):
    with pytest.raises(pm.PriceError, match="ZZZ"):
        manager.create("typo", ["AAA", "ZZZ"], "1d", start=START, end=END)
    assert manager.names() == []


def test_portfolio_name_is_unique_per_user(tech, database):
    with pytest.raises(pm.PortfolioError, match="already have"):
        tech.create("TECH", ["AAA"], "1d", start=START, end=END)
    bob = pm.login_user(database, pm.register_user(
        database, "bob", GOOD_PASSWORD), GOOD_PASSWORD)
    other = pm.PortfolioManager(database, bob, FixedPrices())
    other.create("tech", ["CCC"], "1d", start=START, end=END)
    assert list(tech.get("tech")["stocks"]) == ["AAA", "BBB"]


def test_other_users_cannot_see_or_change_a_portfolio(tech, database):
    bob = pm.login_user(database, pm.register_user(
        database, "bob", GOOD_PASSWORD), GOOD_PASSWORD)
    other = pm.PortfolioManager(database, bob, FixedPrices())
    assert other.names() == []
    for call in (lambda: other.get("tech"),
                 lambda: other.add_stocks("tech", ["CCC"]),
                 lambda: other.remove_stocks("tech", ["AAA"]),
                 lambda: other.update_dates("tech", START, END)):
        with pytest.raises(pm.PortfolioError, match="not found"):
            call()


def test_adding_and_removing_stocks(tech):
    assert tech.add_stocks("tech", ["CCC", "AAA"]) == (["CCC"], ["AAA"])
    with pytest.raises(pm.PriceError):
        tech.add_stocks("tech", ["ZZZ"])
    assert tech.remove_stocks("tech", ["CCC", "ZZZ"]) == (["CCC"], ["ZZZ"])
    assert list(tech.get("tech")["stocks"]) == ["AAA", "BBB"]


def test_new_dates_without_prices_are_refused(tech, monkeypatch):
    monkeypatch.setattr(tech.prices, "known", ())
    with pytest.raises(pm.PriceError, match="AAA, BBB"):
        tech.update_dates("tech", date(1950, 1, 2), date(1950, 2, 1))
    assert tech.get("tech")["start_date"] == START


def test_last_stock_can_be_removed(tech, capsys):
    tech.remove_stocks("tech", ["AAA", "BBB"])
    pm.show_portfolio(tech.get("tech"))
    pm.prices_flow(tech, "tech")
    output = capsys.readouterr().out
    assert "No stocks in portfolio" in output
    assert "Portfolio has no stocks" in output


def test_changes_move_a_portfolio_to_the_top(tech, database):
    tech.create("newer", ["AAA"], "1d", start=START, end=END)
    with database.cursor() as cursor:
        cursor.execute("UPDATE portfolios SET last_edited_at = '2020-01-01'")
    tech.add_stocks("tech", ["CCC"])
    assert tech.names() == ["tech", "newer"]


def test_intraday_portfolio_is_read_only(manager):
    manager.create("day", ["AAA", "BBB"], "1h", period="5d")
    for call in (lambda: manager.add_stocks("day", ["CCC"]),
                 lambda: manager.remove_stocks("day", ["AAA"]),
                 lambda: manager.update_dates("day", START, END)):
        with pytest.raises(pm.PortfolioError, match="read-only"):
            call()
    assert list(manager.get("day")["stocks"]) == ["AAA", "BBB"]


def test_change_covers_the_whole_range(tech, monkeypatch, capsys):
    type_answers(monkeypatch, ["y", "AAA"])
    pm.prices_flow(tech, "tech")
    output = capsys.readouterr().out
    bars = len(pd.bdate_range(START, END))
    assert output.count(f"{bars - 1:+.2f}%") == 2
    assert "Last 10 bars" in output


# price sources


def fake_yfinance(monkeypatch, table):
    """Install a stand-in yfinance that returns one table."""
    calls = []

    def download(tickers, **options):
        calls.append(options)
        return table

    monkeypatch.setitem(sys.modules, "yfinance",
                        types.SimpleNamespace(download=download))
    return calls


def test_yahoo_end_date_is_included(monkeypatch):
    calls = fake_yfinance(monkeypatch, pd.DataFrame())
    assert pm.YahooPrices().fetch(["AAA"], "1d", start=START, end=END) == {}
    assert calls[0]["start"] == "2025-01-02"
    assert calls[0]["end"] == "2025-04-01"


@pytest.mark.parametrize("columns", [
    [("AAA", "Open"), ("AAA", "Close")], [("Open", "AAA"), ("Close", "AAA")],
    ["Open", "Close"]])
def test_every_yahoo_table_layout_is_read(monkeypatch, columns):
    table = pd.DataFrame([[1.0, 2.0]], pd.to_datetime(["2025-01-02"]))
    table.columns = (pd.MultiIndex.from_tuples(columns)
                     if isinstance(columns[0], tuple) else columns)
    fake_yfinance(monkeypatch, table)
    data = pm.YahooPrices().fetch(["AAA"], "1d", start=START, end=END)
    assert data["AAA"]["Close"].tolist() == [2.0]


def test_gaps_do_not_become_the_latest_price(monkeypatch):
    table = pd.DataFrame(
        {("AAA", "Open"): [1.0, 1.0], ("AAA", "Close"): [1.0, 2.0],
         ("BBB", "Open"): [4.0, 4.0], ("BBB", "Close"): [5.0, None],
         ("CCC", "Open"): [0.0, 1.0], ("CCC", "Close"): [3.0, 0.0]},
        pd.to_datetime(["2025-01-02", "2025-01-03"]))
    fake_yfinance(monkeypatch, table)
    data = pm.YahooPrices().fetch(
        ["AAA", "BBB", "CCC"], "1d", start=START, end=END)
    assert data["BBB"]["Close"].tolist() == [5.0]
    assert "CCC" not in data


def test_sample_file_with_gaps_shows_no_infinite_change(tmp_path):
    path = tmp_path / "prices.csv"
    path.write_text("Date,Ticker,Open,High,Low,Close,Volume\n"
                    "2025-01-02,AAA,0,1,1,0,5\n"
                    "2025-01-03,AAA,1,2,1,2,5\n"
                    "2025-01-06,AAA,2,2,2,,5\n", encoding="utf-8")
    data = pm.SamplePrices(path).fetch(["AAA"], "1d", start=START, end=END)
    assert data["AAA"]["Close"].tolist() == [2.0]


@pytest.mark.parametrize("stamp, text", [
    (pd.Timestamp("2025-03-28"), "2025-03-28"),
    (pd.Timestamp("2025-03-28 13:30", tz="UTC"), "2025-03-28 13:30 UTC"),
    (pd.Timestamp("2025-03-28 09:30", tz="America/New_York"),
     "2025-03-28 09:30 EDT")])
def test_a_time_is_shown_with_its_zone(stamp, text):
    assert pm.format_stamp(stamp) == text


def test_missing_yfinance_is_explained(monkeypatch):
    monkeypatch.setitem(sys.modules, "yfinance", None)
    with pytest.raises(pm.PriceError, match="--sample-prices"):
        pm.YahooPrices().fetch(["AAA"], "1d", start=START, end=END)


# menus


def test_whole_session_with_sample_prices(database, monkeypatch, capsys):
    type_answers(monkeypatch, [
        "2", "Dana",                                        # register
        "1", "dana",                                        # log in
        "1", "help", "shops", "acme, bolt, acme,", "1d",    # create
        "2025-01-02", "2025-03-31",
        "3", "shops",                                       # manage
        "1", "y", "BOLT",                                   # prices
        "2", "cork", "3", "bolt, acme, cork",               # empty it
        "1", "4", "2025-02-01", "2025-01-01", "5", "0",
        "0", "0",                                           # log out, exit
    ], [GOOD_PASSWORD] * 3)
    pm.run(database, pm.SamplePrices())
    output = capsys.readouterr().out
    for text in ("User 'dana' registered", "Welcome back, dana!",
                 "CREATING A PORTFOLIO",
                 "Portfolio 'shops' created with 2 stock(s)",
                 "Latest Close: $", "Last 10 bars", "Added CORK",
                 "No stocks in portfolio", "Portfolio has no stocks",
                 "Start date must be before end date", "Last Modified",
                 "Logged out", "Goodbye!"):
        assert text in output, text


def test_back_and_exit_work_at_any_prompt(database, monkeypatch, capsys):
    pm.register_user(database, "ann", GOOD_PASSWORD)
    type_answers(monkeypatch, ["1", "ann", "1", "name", "back", "exit"],
                 [GOOD_PASSWORD])
    pm.run(database, FixedPrices())
    output = capsys.readouterr().out
    assert output.count("--- Portfolio Manager ---") == 2
    assert "Goodbye!" in output


def test_menu_reports_mistakes_and_carries_on(database, monkeypatch, capsys):
    pm.register_user(database, "ann", GOOD_PASSWORD)
    type_answers(monkeypatch, [
        "9", "1", "ann", "1", "ann",                    # one wrong password
        "3", "7", "1", "x", "AAA", "2d", "1d", "soon", "2025-01-02",
        "2999-01-01", "0", "0"], ["Wrong1234", GOOD_PASSWORD])
    pm.run(database, FixedPrices())
    output = capsys.readouterr().out
    for text in ("Invalid username or password", "No portfolios found",
                 "Invalid interval '2d'", "Invalid date 'soon'",
                 "End date cannot be in the future"):
        assert text in output, text
