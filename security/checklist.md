# Security checklist

Based on the OWASP Top 10:2025. Give every area a status, even when nothing changed.

- **sign-in and sessions:** session lifetime, logout, reset and invite links, cookie settings, brute-force limits.
- **access by user and tenant:** every route, job and query checks who is asking and which tenant owns the data. Look for ids taken from the request.
- **input and injection:** SQL, shell, HTML, templates, paths, headers. Size limits on every outside string.
- **secrets and encryption:** where keys live, who can read them, rotation, encryption of tokens at rest, strong algorithms and randomness.
- **dependencies and supply chain:** vulnerable packages, unpinned versions, install scripts, lock file changes, unused packages.
- **build, deploy and hosting settings:** CI permissions, container user, exposed ports, debug modes, default credentials, environment separation.
- **database, backups and personal data:** least-privilege roles, row access, what personal data is kept, deletion requests, tested backups.
- **payments, webhooks and outside services:** signature checks, replay, amounts decided on the server, narrow API scopes.
- **file uploads and outbound requests:** type and size limits, storage access, requests to private addresses, redirects.
- **browser protections:** content security policy, HSTS, framing, cross-site requests, open redirects.
- **logging, alerts and incident response:** sign-in and permission failures are logged without secrets, someone is alerted, there is a plan for a leak.
- **errors, limits and abuse:** failures close access rather than open it, rate limits, costly endpoints, no internals in error pages.
- **AI features and automation:** outside text reaching a model, tools a model can call, model output used as code or HTML, bot permissions.
