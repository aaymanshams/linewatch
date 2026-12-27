FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml ./
COPY linewatch ./linewatch
COPY evals ./evals
COPY sql ./sql
RUN pip install --no-cache-dir -e .
RUN useradd --create-home app && chown -R app /app
USER app
