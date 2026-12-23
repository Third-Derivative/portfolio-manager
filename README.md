# Portfolio Manager

> **Retired, December 2026.** A class project from DSCI 560 at USC (fall
> 2025, a team of three). This is its final version and it gets no more
> updates.

A command line program that keeps lists of stocks and shows their price
history. You make an account, name a portfolio, give it tickers and a date
range, and look at prices, highs, lows and volume. It does not store how many
shares you own, so it shows price changes and not the value of a holding.

## Run it

Python 3.10 or newer.

    pip install -r requirements.txt
    python portfolio_manager_refactored.py                  # Yahoo Finance
    python portfolio_manager_refactored.py --sample-prices  # no internet

Sample prices cover three made-up stocks (ACME, BOLT, CORK), daily, from
2025-01-02 to 2025-03-31.

Everything is saved in one SQLite file, `portfolio.db` in the current folder.
Set the `PORTFOLIO_DB` environment variable to put it elsewhere. Type `help`,
`back` or `exit` at any prompt that is not a password.

- **Interday** portfolios use bars from a day to a quarter, over any past
  dates. You can change them later.
- **Intraday** portfolios use bars from a minute to 90 minutes, over the last 60
  days at most (7 at one minute). They are read-only.

## Test it

    python -m pytest

The tests use a temporary file and fixed prices. They need no server and no
internet.

## What the first version got wrong

| First version | Now |
| --- | --- |
| Could not start on an empty database: it changed a table before creating it | The tables are created first |
| "Total Return" covered only the last 10 rows on the screen | The change covers the whole date range |
| A portfolio with one stock showed no prices with current yfinance | Every table layout from yfinance is read |
| The last day of the date range was left out, because Yahoo's end date is exclusive | Both dates are included |
| Read-only portfolios let you remove stocks | They refuse every change |
| "Exit" is 0 on the first menu, but only 3 worked | 0 exits |
| "Created successfully" was printed before the price check, and nothing was saved if that failed | The message comes after saving |
| A repeated ticker gave the error "name already exists" | Repeats are dropped |
| Periods such as `max` and `0d` passed the 60-day check, and a new portfolio could end in the future | Both are refused |
| Any ticker could be added later, even one with no prices | New tickers, and new dates, must have prices |
| `back` and `exit` were in the help but mostly did nothing | They work at every prompt that is not a password |
| Passwords used one round of SHA-256 with a salt | scrypt with a salt per user, compared in constant time |
| Needed a MySQL server | One SQLite file |

## Not tested

- Live downloads from Yahoo Finance. The code that reads them is tested with
  stand-in tables only.
- Moving accounts over from an old MySQL database. There is no tool for it.

`legacy/` holds the earlier versions, still on MySQL. Only the database
password was taken out.
`portfolio_refactor_plan.md` is the original plan.

## Team

Khang Nguyen was the main engineer. Tanya Charan and Nirali Modi worked on
design and testing, and often committed the team's work. `HISTORY.md` lists
the old commits.
