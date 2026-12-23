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

- The program starts in about half a second and all 37 tests take two, so it was
  left alone. With real prices, most of the wait is Yahoo Finance.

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
