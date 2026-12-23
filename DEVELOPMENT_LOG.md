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
