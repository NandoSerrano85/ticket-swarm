"""Invented verdicts and findings, in the form that the checker's and the reviewer's instructions ask for: file and line,
the input that breaks it, what happens, and the smallest fix. Used by test_notes.py. None of it comes from a real project.

The two halves of the pairs were written before the comparison was tuned. Only TUNE was used to tune it. HELD is for
measuring, and the numbers in docs/self-improvement.md come from it."""

# (what the bot wrote, a piece of each point that has to be kept, in order)
VERDICTS = [
    (  # plain paragraphs
        "VERDICT: FAIL\n\napp/orders/list.py:12: an empty list makes total() divide by zero, so the page fails. Return 0 "
        "first.\n\napp/orders/export.py:40: a date is written in local time, so two servers disagree. Use UTC.",
        ["divide by zero", "written in local time"],
    ),
    (  # a numbered list, then what was checked
        "VERDICT: FAIL\n\n1. app/a.py:12 loses the last row when the list is long.\n2. app/b.py:3 logs the customer email "
        "in plain text.\n\nWhat I checked:\n- Ran the proof, it passes with the change and fails without it\n- Ran all "
        "project checks, they are green",
        ["loses the last row", "logs the customer email"],
    ),
    (  # the finding as a paragraph, and the checks as a list
        "VERDICT: FAIL\n\napp/a.py:12 loses the last row when the list is long.\n\nI checked:\n- the proof passes with the "
        "change\n- the new test fails without it",
        ["loses the last row"],
    ),
    (  # ticked boxes
        "VERDICT: FAIL\n- [x] ran the proof with the change in place\n- [x] read the whole diff against main\n- [ ] the "
        "search endpoint returns orders of other tenants",
        ["orders of other tenants"],
    ),
    (  # headings around it
        "VERDICT: FAIL\n\n## Problems\n\n- app/search.py:8: a quote in the name breaks the query and the page fails.\n\n"
        "## Tried\n\n- signed out, the page redirects to the login\n- an oversized value is refused",
        ["quote in the name"],
    ),
    (  # a numbered title, and labelled lines without an indent
        "VERDICT: FAIL\n\n1. The export writes local time\n- File: app/export.py:40\n- Input: an order made at midnight\n"
        "- What happens: it lands on the wrong day\n- Fix: write UTC\n\n2. The search ignores the tenant\n- File: "
        "app/search.py:8\n- Input: a name that two tenants have\n- What happens: both are listed\n- Fix: filter by tenant",
        ["export writes local time", "search ignores the tenant"],
    ),
    (  # headings as titles
        "VERDICT: FAIL\n\n### Finding 1: export writes local time\n\nFile: app/export.py:40. An order made at midnight lands "
        "on the wrong day.\n\n### Finding 2: search ignores the tenant\n\nFile: app/search.py:8. Both tenants are listed.",
        ["export writes local time", "search ignores the tenant"],
    ),
    (  # other marks for a list
        "VERDICT: FAIL\n(1) the cancel button deletes the whole order without asking\n(2) the total is rounded before the "
        "tax is added",
        ["cancel button deletes", "rounded before the tax"],
    ),
    (
        "VERDICT: FAIL\na) the cancel button deletes the whole order without asking\nb) the total is rounded before the tax "
        "is added",
        ["cancel button deletes", "rounded before the tax"],
    ),
    (  # small is a mark, and also a word
        "VERDICT: FAIL\n- Small screens cut off the save button below the fold\n- `small` the helper could have a shorter "
        "name\n- **small** a comment repeats what the code says\n- small: an import is not used anywhere\n- Small amounts "
        "are rounded down to zero",
        ["Small screens cut off", "Small amounts are rounded"],
    ),
    (  # a colon before a code block
        "VERDICT: FAIL\n- app/a.py:3 calls the wrong function for refunds:\n\n```python\ncharge(order)\n```\n\n- app/a.py:9 "
        "never closes the file after an error",
        ["wrong function for refunds", "never closes the file"],
    ),
    (  # a table
        "VERDICT: FAIL\n\napp/a.py:3 returns the price without any currency.\n\n| input | result |\n|---|---|\n| 10 euros | "
        "10 |\n| 10 dollars | 10 |",
        ["without any currency"],
    ),
    (  # marks of the security notes and what to remember
        "VERDICT: FAIL\n- OUTSIDE: lib/money.py:7 rounds every amount down to whole cents\nSECURITY: reads a password - it "
        "is not stored\nREMEMBER: the tests need make seed first\nNOTE: app/a.py:1 could be shorter",
        ["rounds every amount down"],
    ),
    (  # a pass over what is fine, after the finding
        "VERDICT: FAIL\n\napp/a.py:3: a second run adds the same rows again.\n\nEverything else is fine.\n\nAll tests pass.",
        ["adds the same rows"],
    ),
    (  # a heading that says it is fine
        "VERDICT: FAIL\n\n- app/a.py:3: a second run adds the same rows again.\n\nWhat is fine:\n- the access check works "
        "for another tenant\n- the errors are shown to the user",
        ["adds the same rows"],
    ),
    (  # steps under one entry
        "VERDICT: FAIL\n1. app/a.py:3: the upload is kept when the check fails.\n   - send a file of 30 MB\n   - the disk "
        "fills up\n2. app/b.py:9: the link in the mail points to the test server.",
        ["upload is kept", "points to the test server"],
    ),
    (  # what the reviewer writes before the list
        "VERDICT: FAIL\nI found two problems:\n\n- the retry sends the same payment twice after a timeout\n- the webhook "
        "accepts a request without any signature",
        ["same payment twice", "without any signature"],
    ),
]

# ---------- the same problem in other words ----------
SAME_TUNE = [
    (
        "app/export.py:40: dates are written in local time, so two servers disagree. Use UTC.",
        "app/report.py:12: the report writes dates in local time. An order at midnight lands on the wrong day.",
    ),
    (
        "app/search.py:8: the query has no tenant filter, so another tenant's orders are listed.",
        "app/list.py:3: orders are listed without a tenant filter. Add one.",
    ),
    (
        "app/sync.py:30: the error is swallowed and the user is told it worked.",
        "app/mail.py:9: errors are swallowed here, and the user still sees that it worked.",
    ),
    (
        "tests/test_a.py:4: the new test passes with the logic removed, so it proves nothing.",
        "tests/test_b.py:9: this test still passes when the logic is removed.",
    ),
    (
        "app/total.py:5: an empty list makes the average divide by zero.",
        "app/stats.py:22: the average divides by zero for an empty list. Return 0.",
    ),
    (
        "app/api.py:14: the endpoint has no access check. A signed-out user can call it.",
        "app/admin.py:2: there is no access check on this endpoint, so signed-out users can call it.",
    ),
    (
        "app/pay.py:51: a retry charges the card twice.",
        "app/charge.py:8: the card is charged twice when the request is retried.",
    ),
    (
        "app/log.py:3: the email address of the customer is written to the log.",
        "app/auth.py:77: the customer's email address ends up in the log.",
    ),
    (
        "app/money.py:9: prices are stored as floats, so the totals drift by a cent.",
        "app/invoice.py:4: a price is kept as a float and the total drifts by cents.",
    ),
    (
        "app/upload.py:12: the file handle is never closed after an error.",
        "app/import.py:40: after an error the file handle is never closed.",
    ),
    (
        "app/page.tsx:18: the button has no accessible name, so a screen reader says nothing.",
        "app/form.tsx:7: this button has no accessible name for a screen reader.",
    ),
    (
        "app/db.py:33: the SQL is built from user input, so a quote breaks the query.",
        "app/find.py:6: user input goes straight into the SQL query. A quote breaks it.",
    ),
    (
        "app/job.py:21: running the job twice inserts duplicate rows.",
        "app/cron.py:5: a second run of the job inserts the rows again as duplicates.",
    ),
    (
        "app/view.py:90: the list is not paginated, so 10,000 orders load at once.",
        "app/feed.py:11: all orders load at once because the list is not paginated.",
    ),
    (
        "app/time.py:2: the timeout is missing on the outbound request, so a slow server hangs the worker.",
        "app/hook.py:19: the outbound request has no timeout and a slow server hangs the worker.",
    ),
]

# ---------- different problems ----------
DIFF_TUNE = [
    (
        "app/a.py:3: the total is rounded before the tax is added.",
        "app/b.py:9: the total is rounded after the tax is added.",
    ),
    ("app/a.py:3: an empty customer name crashes the page.", "app/b.py:9: an empty customer email crashes the page."),
    ("docs/db.md:3: use the staging database for the checks.", "docs/db.md:9: never use the staging database."),
    ("tests/a.py:1: no test covers the empty list.", "tests/b.py:1: no test covers the timeout."),
    (
        "app/a.py:3: there is no test for the new error path.",
        "app/b.py:9: there is no test for the new date filter.",
    ),
    (
        "app/a.py:3: the new function does not handle an empty list.",
        "app/b.py:9: the new function does not handle a negative price.",
    ),
    ("app/a.py:3: the endpoint is missing an access check.", "app/b.py:9: the endpoint is missing a rate limit."),
    (
        "app/a.py:3: the value can be None here and the call crashes.",
        "app/b.py:9: the value can be stale here and the total is wrong.",
    ),
    (
        "app/a.py:3: errors are swallowed without a log line.",
        "app/b.py:9: errors are shown to the user with a stack trace.",
    ),
    (
        "app/a.py:3: the price is shown without the currency.",
        "app/b.py:9: the price is shown without the tax.",
    ),
    (
        "app/a.py:3: a deleted order still appears in the search.",
        "app/b.py:9: a deleted order still appears in the export.",
    ),
    (
        "app/a.py:3: the date filter includes the last day twice.",
        "app/b.py:9: the date filter drops the last day.",
    ),
    (
        "app/a.py:3: the upload accepts files of any size.",
        "app/b.py:9: the upload accepts files of any type.",
    ),
    ("app/a.py:3: the token is written to the log.", "app/b.py:9: the token is written to the URL."),
    (
        "app/a.py:3: the retry waits forever when the server is down.",
        "app/b.py:9: the worker waits forever when the queue is empty.",
    ),
]

# ---------- held out: not used for tuning ----------
SAME_HELD = [
    (
        "app/auth.py:10: the session is not ended at logout, so the old cookie still works.",
        "app/logout.py:4: after logout the old session cookie still works.",
    ),
    (
        "app/cart.py:31: a negative quantity is accepted and lowers the total.",
        "app/order.py:8: the form accepts a negative quantity, which lowers the total.",
    ),
    (
        "app/list.py:7: one query runs for each row, so a long list takes seconds.",
        "app/table.py:52: a query runs for every row and long lists take seconds to load.",
    ),
    (
        "app/mail.py:16: the link in the mail points to the test server.",
        "app/invite.py:3: invite mails link to the test server.",
    ),
    (
        "app/sort.py:5: names are sorted by bytes, so lower case names come last.",
        "app/people.py:27: lower case names are listed last because the sort compares bytes.",
    ),
    (
        "app/search.py:44: a percent sign in the search text matches every row.",
        "app/filter.py:9: searching for a percent sign returns all rows.",
    ),
    (
        "app/export.py:60: a comma in a name shifts the columns of the CSV.",
        "app/csv.py:2: names with a comma are not quoted in the CSV and the columns shift.",
    ),
    (
        "app/save.py:13: two users saving at once overwrite each other's change.",
        "app/edit.py:35: when two users save at the same time, one change is lost.",
    ),
    (
        "app/env.py:6: the default password stays active in production.",
        "app/seed.py:18: production keeps the default password.",
    ),
    (
        "app/queue.py:29: a failed job is removed from the queue and never retried.",
        "app/worker.py:41: a job that fails is dropped from the queue without a retry.",
    ),
    (
        "app/img.py:12: pictures are loaded at full size, so the page is slow on a phone.",
        "app/gallery.tsx:8: the gallery loads full size pictures and is slow on phones.",
    ),
    (
        "app/api.py:70: the response includes the password hash of every user.",
        "app/users.py:15: the users endpoint returns password hashes.",
    ),
    (
        "app/clock.py:3: the test depends on the current date and fails in January.",
        "tests/test_year.py:11: this test breaks in January because it reads today's date.",
    ),
    (
        "app/perm.py:24: a viewer can delete a project by calling the API directly.",
        "app/routes.py:90: deleting a project is not checked in the API, so a viewer can do it.",
    ),
    (
        "app/cache.py:8: the cache key leaves out the language, so users see the wrong language.",
        "app/render.py:37: pages are cached without the language in the key and show the wrong one.",
    ),
]

DIFF_HELD = [
    (
        "app/a.py:3: the session is not ended at logout.",
        "app/b.py:9: the session is not ended after a password change.",
    ),
    ("app/a.py:3: a negative quantity is accepted.", "app/b.py:9: a negative discount is accepted."),
    (
        "app/a.py:3: one query runs for each row of the list.",
        "app/b.py:9: one request is sent for each row of the list.",
    ),
    ("app/a.py:3: names are cut off after 20 characters.", "app/b.py:9: names are sorted by their first character."),
    (
        "app/a.py:3: the export skips orders without a date.",
        "app/b.py:9: the export skips orders without a customer.",
    ),
    ("app/a.py:3: the job runs twice after a restart.", "app/b.py:9: the job does not run after a restart."),
    (
        "app/a.py:3: the check allows more than ten uploads.",
        "app/b.py:9: the check allows less than one upload.",
    ),
    (
        "app/a.py:3: the response includes the password hash.",
        "app/b.py:9: the response includes the internal id.",
    ),
    (
        "app/a.py:3: a failed payment is shown as paid.",
        "app/b.py:9: a failed payment is charged again.",
    ),
    (
        "app/a.py:3: the link in the mail has expired when it arrives.",
        "app/b.py:9: the link in the mail never expires.",
    ),
    (
        "app/a.py:3: the new test uses the real network.",
        "app/b.py:9: the new test uses the real clock.",
    ),
    (
        "app/a.py:3: the page crashes on an empty search.",
        "app/b.py:9: the page freezes on a very long search.",
    ),
    (
        "app/a.py:3: amounts are summed across different currencies.",
        "app/b.py:9: amounts are shown in the wrong currency.",
    ),
    (
        "app/a.py:3: the lock is released before the file is written.",
        "app/b.py:9: the lock is never released when writing fails.",
    ),
    (
        "app/a.py:3: a viewer can delete a project.",
        "app/b.py:9: a viewer can rename a project.",
    ),
]
