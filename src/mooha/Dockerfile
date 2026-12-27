# What agents run commands in: Python, Node.js, Git, a compiler, and language servers for Python and TypeScript.
FROM python:3.13
COPY --from=node:24-slim /usr/local /usr/local
RUN git config --system --add safe.directory '*' \
 && pip install --no-cache-dir pytest ruff uv \
 && npm install --global pyright typescript@7
