FROM node:18 AS frontend_builder

WORKDIR /app

COPY package.json package-lock.json /app/

RUN npm ci

COPY . /app/

RUN npm run build

FROM python:3.11-alpine AS web

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

WORKDIR /code

RUN pip install poetry==2.1.1
COPY pyproject.toml poetry.lock /code/
RUN poetry config virtualenvs.create false
RUN poetry install --only main --no-root --no-interaction
COPY . /code
COPY --from=frontend_builder /app/static/js/ /code/static/js/
COPY --from=frontend_builder /app/static/css/ /code/static/css/

RUN SECRET_KEY=collectstatic-only python manage.py collectstatic --noinput

EXPOSE 8000

CMD ["daphne", "-b", "0.0.0.0", "splashcat.asgi:application"]

FROM caddy:2-alpine AS assets

COPY deploy/assets.Caddyfile /etc/caddy/Caddyfile
COPY --from=web /code/staticfiles /srv/static
COPY --from=web /code/battles/format_schemas /srv/schemas

EXPOSE 8081

# Fly and other untargeted builds still get Django.
FROM web AS runtime
