# India Bank Statements

Import Indian bank statements from Excel or CSV into Odoo. Free, LGPL-3, for Odoo 17, 18, 19 and 20.
Published by [Scidecs](https://www.scidecs.com).

Odoo Community can store bank statements but has no way to import the file a bank gives you. This app reads the
file, shows every row, and creates one bank statement when you confirm.

## What it does

- Reads `.csv` and other delimited text, `.xlsx`, `.xls`, and web pages saved as `.xls`.
- Finds the heading row below the bank's address block, and leaves out totals, summaries and footer text.
  Every row left out is listed with the reason.
- Reads separate debit and credit columns, one signed amount, or one amount with Dr/Cr.
- Reads `1,23,456.78`, `₹`, `Rs.`, `(500.00)`, `500.00-` and `500.00 Dr`. Anything unclear, such as `1234,56`, is an
  error on that row, not a guess.
- Reads dates day first unless only month first fits, and warns when Excel seems to have swapped day and month.
- Checks the running balance row by row and turns newest-first files round.
- Takes the opening and closing balance from the file, or works them out from the balance column.
- Finds the payment type, the UTR, UPI or IMPS number and the UPI ID in the description.
- Leaves out transactions that are already in the journal, so files may overlap.
- Suggests a partner by UPI ID or name. Nothing is filled in until you accept it.
- Saves the columns per bank journal for the next file.
- Imports every ticked row or none. **Undo Import** removes the statement until a transaction is matched.

## Use

1. **Bank Statements > Import Statements > New**: choose the bank journal, add the file, select **Read File**.
2. Look at the rows. If a column is wrong, set it in the **Columns** tab and select **Apply Changes**.
3. Read the points in the yellow box, if any, and tick that you checked them.
4. Select **Import Transactions**.

A sample file with invented transactions is in `static/samples/sample_statement.csv`, linked on the first screen.

## Bank layouts

No Indian bank we looked at publishes a specification of its Excel or CSV download, so the app reads the headings
instead of relying on a list of banks.

| Layout | Basis | Tested with a real file |
|---|---|---|
| HDFC Bank column names | The same seven headings in several independent public descriptions, for example [cleanstmt.com](https://www.cleanstmt.com/convert/hdfc-bank) | No |
| All other banks | Read from your file, then saved for that journal | No |

All tests use files made up for this app. Reversals written as negative debits, debits always written as negative,
and newest-first lists are covered because
[a public survey of 25 banks' statements](https://smartxtract.com/indian-bank-statement-formats/) reports them.

The RTGS UTR of 22 characters is defined by the RBI. The 16-character NEFT reference and the 12-digit UPI and IMPS
number are common practice, not a published rule, so check a reference before you rely on it.

## Limits

- No PDF, password-protected, `.xlsb`, OFX, QIF, MT940 or CAMT files, and no direct bank connection.
- 10 MB, 20,000 rows and 5,000 transactions per file.
- One sheet and one bank account per file.
- It does not match transactions with invoices or payments. Community has no matching screen; the transactions are
  posted against the journal's suspense account, ready for your accountant or for Enterprise's bank matching.
- A transaction with the same date and amount but other text is only marked "Possibly in Odoo"; you decide.

## Who can use it

Odoo Community gives nobody the right to create bank statements. The app adds the group **Import bank statements**,
which holds that right and nothing else, and gives it to accounting administrators and to users who already have
Odoo's basic accounting rights. Users who only have Invoicing don't see the app. Every record follows Odoo's company rules.

The uploaded file and its rows stay in your database with the import record.

## Usage reporting and update alerts

After an install or upgrade from Apps, an administrator is asked once for an email or phone number for update alerts and set-up help. *Skip* sends no contact details and you are not asked again. The daily usage report is separate: see it, or turn it off, in Updates & Alerts.

The app checks once a day for updates and critical fixes and shows them in *Bank Statements > Updates & Alerts*. The daily report
contains an install ID, the Odoo address, company names and country, Odoo and app versions, user counts,
record counts for this app and an alert contact if you entered one. Never account numbers, transactions, balances, names or the statement file.
Turn it off on the same screen. Each administrator gets one to-do per new version, removed after the upgrade.

## Development

The source is in Odoo 19 form. `python3 scripts/make_series.py <17|18|19|20> <folder>` writes the version for one Odoo release.
The file reader in `tools/` has no Odoo imports.
