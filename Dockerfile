FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml ./
# Install the libraries first, so a code change does not download them again.
RUN mkdir linewatch evals && pip install --no-cache-dir -e ".[dev]"
COPY . .
RUN useradd --create-home app && chown -R app /app
USER app
