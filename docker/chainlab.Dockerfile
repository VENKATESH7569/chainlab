# The platform itself. No build step, no Node, no bundler: the dashboard is
# three static files and the API is the standard library.
FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir .

RUN useradd --create-home --uid 10001 chainlab \
 && mkdir -p /data \
 && chown -R chainlab:chainlab /data
USER chainlab

EXPOSE 8080
ENV CHAINLAB_DATABASE=/data/chainlab.sqlite3
ENTRYPOINT ["chainlab", "serve", "--host", "0.0.0.0", "--port", "8080"]
