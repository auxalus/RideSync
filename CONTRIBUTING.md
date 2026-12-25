# Contributing to RideSync

## Branch and pull-request workflow

- Start from an up-to-date `main` branch.
- Create a focused branch such as `feature/map-markers`, `fix/otp-delivery`,
  or `chore/ci-checks`.
- Do not push implementation commits directly to `main`; open a pull request
  and wait for CI checks before merging.
- Keep commits focused and use descriptive messages.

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
