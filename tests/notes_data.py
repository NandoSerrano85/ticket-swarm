"""Invented pairs of rules and short requests, as a bot writes them after `RULE:` and a person in a comment. Used by
test_notes.py. None of it comes from a real project.

The two HELD lists were written before the comparison was tuned, and it was never tuned on them. The numbers in
docs/self-improvement.md come from them."""

# ---------- held out: not used for tuning ----------
SAME_HELD = [
    ("Write every date in UTC", "All dates must be written in UTC"),
    ("Every endpoint must check who is signed in", "Check who is signed in at every endpoint"),
    ("Add a test for each new error path", "Each new error path needs a test"),
    ("Filter every query by tenant", "All queries must filter by the tenant"),
    ("Never log a customer's email address", "Do not log the email address of a customer"),
    ("Give every outbound request a timeout", "Every outbound request needs a timeout"),
    ("Keep money as whole cents, not floats", "Money must be kept in whole cents, never as floats"),
    ("Close files also when an error happens", "Files must be closed when an error happens too"),
    ("Paginate every list that can grow", "Lists that can grow must be paginated"),
    ("A retried request must not charge twice", "Never charge twice when a request is retried"),
    ("Show the user an error when saving fails", "When saving fails, the user must see an error"),
    ("Every button needs an accessible name", "Give each button an accessible name"),
    ("Pass user input to SQL as parameters", "User input must reach SQL only as parameters"),
    ("Running a job twice must not add rows twice", "A job that runs twice must not insert the rows twice"),
    ("Update the docs when a setting changes", "A changed setting must be updated in the docs"),
    ("Never use the real network in tests", "Tests must not use the real network"),
    ("Escape commas and quotes in CSV exports", "CSV exports must escape quotes and commas"),
    ("End every session at logout", "Logout must end the session"),
    ("Check the file size before an upload is stored", "An upload must be checked for its size before it is stored"),
    ("A migration must work on a full database", "Migrations have to work on a database that is full"),
]
DIFF_HELD = [
    ("Write every date in UTC", "Write every amount in euros"),
    ("Every endpoint must check who is signed in", "Every endpoint must limit how often it is called"),
    ("Add a test for each new error path", "Add a log line for each new error path"),
    ("Filter every query by tenant", "Sort every query by date"),
    ("Never log a customer's email address", "Never show a customer's email address to other users"),
    ("Give every outbound request a timeout", "Give every outbound request a retry"),
    ("Close files when an error happens", "Roll back the transaction when an error happens"),
    ("Paginate the list of orders", "Cache the list of orders"),
    ("A retried request must not charge twice", "A retried request must not send a second email"),
    ("Show the user an error when saving fails", "Show the user a spinner while saving runs"),
    ("Every button needs an accessible name", "Every button needs a visible focus ring"),
    ("Check the size of an upload before it is stored", "Check the type of an upload before it is stored"),
    ("Keep the session for at most 30 minutes", "Keep the session for at most 90 minutes"),
    ("Round prices up to whole cents", "Round prices down to whole cents"),
    ("Turn caching on for signed-out pages", "Turn caching off for signed-out pages"),
    ("Allow guests to see the price list", "Forbid guests to see the price list"),
    ("A viewer must not delete a project", "A viewer must not rename a project"),
    ("Validate the form on the server", "Validate the form in the browser"),
    ("Write the audit row before the order is saved", "Write the audit row after the order is saved"),
    ("Send the report to the owner of the project", "Send the report to the members of the project"),
]

# ---------- for tuning ----------
SAME_TUNE = [
    ("Dates must use the ISO format in every export", "Every export must use the ISO format for dates"),
    ("Dates in an export must use ISO format", "Dates must use the ISO format in every export"),
    ("Check access on every new endpoint", "Every new endpoint needs an access check"),
    ("Filter orders by tenant in every query", "Every query of orders must filter by tenant"),
    ("Write a test that fails without the change", "The test must fail without the change"),
    ("Never write a password to the log", "Do not write passwords to the log"),
    ("Handle an empty list without an error", "An empty list must not cause an error"),
    ("Refuse negative quantities in forms", "Forms must refuse a negative quantity"),
    ("Store times with their time zone", "Times must be stored with a time zone"),
    ("Do not swallow errors, report them", "Errors must be reported and not swallowed"),
    ("Every new column needs a migration", "Add a migration for every new column"),
    ("Label every field of a form", "Every form field needs a label"),
    ("Escape user text before it goes into HTML", "User text must be escaped before it goes into HTML"),
    ("Release the lock also when writing fails", "The lock must be released when writing fails too"),
    ("Return 404 for a missing order", "A missing order must return 404"),
    ("Keep secrets out of the repository", "No secrets may be kept in the repository"),
    ("Use the shared date helper for formatting", "Format dates with the shared date helper"),
    ("Give each background job a time limit", "Every background job needs a time limit"),
    ("Do not break existing API fields", "Existing API fields must not be broken"),
    ("Cover the logged-out case in a test", "Add a test for the logged-out case"),
]
DIFF_TUNE = [
    # from the second review
    (
        "The login page shows a stack trace when the database server is down",
        "The login page shows a stack trace when the user name is empty",
    ),
    (
        "The login page shows a stack trace when the database server is down",
        "The login page shows a stack trace when a link has expired",
    ),
    (
        "The login page shows a stack trace when the user name is empty",
        "The login page shows a stack trace when a link has expired",
    ),
    ("The price is rounded up", "The price is rounded down"),
    ("The API returns 200 for a missing order", "The API returns 500 for a missing order"),
    ("Rows are added twice when the import runs again", "Rows are deleted when the import runs again"),
    ("The user can see orders", "The user can see orders of other tenants"),
    (
        "Access is checked for the order but not for its invoice lines",
        "Access is checked for the invoice lines but not for its order",
    ),
    # others
    ("An empty customer name must be refused", "An empty customer email must be refused"),
    ("Use the staging database for checks", "Never use the staging database for checks"),
    ("Round the total before the tax is added", "Round the total after the tax is added"),
    ("Add a test for the empty list", "Add a test for the timeout"),
    ("Show the price with its currency", "Show the price with its tax"),
    ("A deleted order must leave the search", "A deleted order must leave the export"),
    ("Limit uploads by size", "Limit uploads by type"),
    ("Never write the token to the log", "Never write the token to the URL"),
    ("Set the flag to true for new users", "Set the flag to false for new users"),
    ("Enable the export button for viewers", "Disable the export button for viewers"),
    ("Check access before the order is shown", "Check access before the order is deleted"),
    ("Keep at most 10 rows in the preview", "Keep at most 100 rows in the preview"),
]
