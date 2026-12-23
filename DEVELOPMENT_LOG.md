# Development log

## 2026-12-22: final version

- Moved from MySQL to SQLite and made the price source replaceable. Added
  made-up sample prices.
- Fixed the bugs listed in the README. Each was reproduced first by running
  the old code with stand-ins for MySQL and yfinance.
- Replaced salted SHA-256 with scrypt. Old password hashes don't carry over.
- Logging out now returns to the login menu instead of ending the program.
- Took a hard-coded (placeholder) database password out of
  `legacy/portfolio_manager_prototype.py`. It now reads `DB_PASSWORD`.
- Added tests.

## 2026-12-23: speed checked, nothing changed

- The program starts in about a third of a second, so it was left alone. With
  real prices, most of the wait is Yahoo Finance.

## 2026-12-23: every number checked a second way

- Latest close, high, low, average volume and change were worked out separately
  for 12 combinations of stock and dates. The program was right in all of them.
- The first version's returns had been quoted wrong outside this repo, because
  only one of its two date mistakes was counted. For January 2 to March 31 it
  shows +1.20% for ACME, +3.21% for BOLT and +0.26% for CORK. The real changes
  are +9.29%, -12.93% and -0.26%.
- Times now show their zone. Yahoo's bars come in UTC in some yfinance versions.
- Changing the dates checks that prices exist, as creating a portfolio does.
- Bars with a zero or missing open or close are skipped. They gave "inf%".
- scrypt now runs at the strength OWASP asks for at this memory size (p=5, it
  was 1). Accounts made with the older setting have to be made again.
- yfinance 0.2.65 or newer is needed. 0.2.51 refuses periods such as `7d`.

## What went wrong, and next time

In the class version:

- The code could only run with a MySQL server and a live connection, so its
  bugs were hard to repeat and easy to miss.
- Passwords were hashed with SHA-256, which is made to be fast. That helps
  whoever is guessing.

Next time:

- Make the database and the price source replaceable on the first day, so that
  tests need neither.
- Use a slow password hash from the standard library, such as scrypt.
- Write a test for a bug before fixing it.
