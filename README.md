<h1 align="center">
<img src="static/images/judd-pride.png" width="150" />
<br>
<b>Splashcat</b>
</h1>

[Splashcat](https://splashcat.ink) is an award-winning service to track Splatoon 3 battles. Built upon
Django, htmx, _hyperscript, and Tailwind CSS.

## How to contribute

Thank you for taking the time to contribute to Splashcat! We appreciate your help. There are multiple ways you can help:

- [Getting Started](#getting-started)
- [Contributing to the codebase](#contributing-to-the-codebase)
- [Reporting bugs](#reporting-bugs)
- [Donating](https://github.com/sponsors/catgirlinspace)

## Getting Started

Required dependencies:
[Python](https://www.python.org/downloads/),
[Poetry](https://python-poetry.org/docs) &
[Node.js + npm](https://docs.npmjs.com/downloading-and-installing-node-js-and-npm).

1. Fork the repository
2. Clone the repo and change directory:
    ```sh
    git clone https://github.com/your-username/splashcat.git
    cd splashcat
    ```
3. Copy `.env.example` to `.env` and add required environment variables  
    To generate a `SECRET_KEY`:
    ```sh
    openssl rand -base64 50 | tr -dc 'a-zA-Z0-9!@#$%^&*(-_=+)' | head -c 50
    ```
4. Install dependencies:
    ```sh
    poetry install
    npm install
    npx update-browserslist-db@latest
    ```
5. Build the frontend CSS/JS:
    ```sh
    npm run build
    poetry run python manage.py collectstatic
    ```
6. Run the web server:
    ```sh
    poetry run python manage.py runserver
    ```

## Contributing to the codebase

1. **Create a branch** for your feature or fix:
    ```bash
    git checkout -b myfeature
    ```
2. **Commit your changes**:
    ```bash
    git commit -m "Description of the change"
    ```
3. **Push** to the branch:
    ```bash
    git push origin myfeature
    ```
4. **Submit a pull request**

## Reporting Bugs

If you've found a bug in Splashcat
please [report it!](https://github.com/splashcat-ink/splashcat/issues/new)
If it's a security vulnerability please contact splashcat@rosalina.saige.ink or use GitHub's tools for reporting
security issues. Do **not** use a public GitHub issue.

## Donating

[Splashcat Supporter](https://splashcat.ink/sponsor/) is US$20/year and unlocks favorite colors, page backgrounds,
and a supporter badge. You can also donate separately through [GitHub Sponsors](https://github.com/sponsors/catgirlinspace).

## Contact

There's a Splashcat Discord server at https://discord.gg/JPFwvbSWMS and GitHub Discussions are available
at https://github.com/orgs/splashcat-ink/discussions.

## License

Splashcat is licensed under the terms of
the [AGPL-3.0 license](https://github.com/splashcat-ink/splashcat/blob/main/LICENSE).
