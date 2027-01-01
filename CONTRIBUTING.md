# Contributing to RideSync

## Branch and pull-request workflow

- Start from an up-to-date `main` branch.
- Create a focused branch such as `feature/map-markers`, `fix/otp-delivery`,
  or `chore/ci-checks`.
- Do not push implementation commits directly to `main`; open a pull request
  and wait for CI checks before merging.
- Keep commits focused and use descriptive messages.

## Commit messages and push threshold

- Use Conventional Commit types such as `feat:`, `fix:`, `refactor:`, `docs:`,
  and `chore:` followed by a concise description.
- When a focused change exceeds 300 changed lines (additions plus deletions),
  push that completed change to its feature branch before starting unrelated
  work. Keep commits scoped to the real purpose of the change; do not split or
  combine work just to obscure its size or intent.

## Before opening a pull request

Run the relevant checks locally:

```bash
python manage.py test
ruff check .
cd whatsapp_gateway && npm ci && npm run format && npm run check
```

Include a summary, test results, and any migration or configuration changes in
the pull request. Never commit `.env` files, API keys, passwords, database
exports, or WhatsApp session credentials.
