# Changelog

## 1.0.1 (December 2026)

Clearer screens and a new store page. No change to how files are read or to your data.

- More room for the description in the preview. The reference is now an optional column there, and stays visible under Transactions.
- An imported file no longer shows the Suggestion and Status columns.
- No zero amounts for files that are not read yet or for rows with an error.
- Full column headings under Import Statements and Transactions; the payment type is an optional column there.
- First Rows is laid out as an even table with narrow row numbers.
- After an install or upgrade from Apps, an administrator can leave an email or phone number for update alerts and set-up help. It is asked once and can be skipped.

## 1.0.0 (December 2026)

First release for Odoo 17, 18, 19 and 20.

- Import CSV, XLSX and XLS bank statements into a bank or credit card journal.
- Finds headings, date order, debit and credit style, Indian number formats, balances and footer text.
- Preview with column choice saved per journal, running-balance check and errors per row.
- Leaves out transactions already in Odoo; marks doubtful ones for you to decide.
- Reads UTR, UPI and IMPS numbers and UPI IDs; suggests partners for you to accept.
- Imports all ticked rows or none, with Undo Import.
- Usage reporting and update alerts, with an off switch in Bank Statements > Updates & Alerts.
