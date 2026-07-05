# Contributing to Splashcat

Thanks for helping improve Splashcat. This project powers Splatoon battle tracking and is built with Django, htmx, _hyperscript, Tailwind CSS, Postgres, Redis, Celery, Python, and a small Node-based frontend build.

## Before you start

Please read the existing project docs first:

- `README.md` for local setup and environment variables
- `ARCHITECTURE.md` for the system layout
- `SECURITY.md` for responsible disclosure guidance

## Ways to contribute

You can help by:

- fixing bugs
- improving the UI or frontend behavior
- improving notifications, battle tracking, or asset handling
- writing or updating documentation
- reporting clear, reproducible issues
- helping with security reports through the private security process

## Local setup

The project expects:

- Python
- Poetry
- Node.js and npm

A typical local setup looks like this:

```bash
git clone https://github.com/your-username/splashcat.git
cd splashcat

cp .env.example .env
# fill in the required environment variables
# generate a SECRET_KEY if needed:
openssl rand -base64 50 | tr -dc 'a-zA-Z0-9!@#$%^&*(-_=+)' | head -c 50

poetry install
npm install
npx update-browserslist-db@latest

npm run build
poetry run python manage.py collectstatic
poetry run python manage.py runserver
```

If you are only changing backend code, you may still need the frontend build to complete successfully because static assets are part of the app.

## Development workflow

1. Fork the repository.
2. Create a branch for your change.
3. Make small, focused commits.
4. Keep changes scoped to one issue or feature when possible.
5. Test the change locally.
6. Open a pull request with a clear summary.

Example branch names:

```bash
git checkout -b fix/battle-filter
git checkout -b feat/notification-ui
git checkout -b docs/setup-notes
```

Example commit messages:

```bash
git commit -m "Fix battle result filter behavior"
git commit -m "Improve notification settings UI"
git commit -m "Update local setup instructions"
```

## Code style

Please follow the style already used in the repository.

A few practical guidelines:

- keep Python code readable and explicit
- match existing Django patterns in the app you are touching
- keep HTML templates simple and consistent with the current htmx/_hyperscript approach
- use Tailwind utilities in the same style as surrounding UI
- avoid unrelated refactors in the same pull request

## UI changes

For user-facing changes, include:

- a short description of what changed
- screenshots or a screen recording when useful
- notes on any browser or responsive behavior you checked

## Bugs and fixes

When reporting or fixing a bug, include enough detail for someone else to reproduce it.

A good bug report usually has:

- what happened
- what you expected instead
- exact steps to reproduce
- any relevant logs, error messages, or screenshots
- the browser, OS, and account state if relevant

## Pull requests

Please open pull requests against the main branch.

A strong pull request should:

- explain the problem and the solution
- link the related issue when there is one
- keep the diff focused
- mention any setup or migration steps
- note anything reviewers should pay attention to

If your change affects the frontend or static assets, mention the build or collectstatic step you used.

## Security issues

Do not open a public issue for security vulnerabilities.

Follow the instructions in `SECURITY.md` and use the private reporting path instead.

## Community

For discussion and coordination, use the project’s Discord server or GitHub Discussions when appropriate.

## License

By contributing, you agree that your contributions will be licensed under the repository’s AGPL-3.0 license.
