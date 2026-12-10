# Security policy

## Reporting a vulnerability

Please do not post exploit details, keys or personal data in a public issue.

Use GitHub's private vulnerability reporting on this repository (Security tab -> "Report a
vulnerability"). If that button is not available, open an issue that only says you have a
security report and ask for a private channel.

This is a one-person project; there is no guaranteed response time.

## Scope notes

- Secrets belong in local environment files or a secret store, never in git.
- The Supabase service-role key is for the worker and the server-side company approval
  action only.
- Known open security items are listed in `KNOWN_ISSUES.md`.
