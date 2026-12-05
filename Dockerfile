# CAPMAP:BEGIN deploy.agent_image
# Agent image: FastAPI UI + LangGraph workflow + headless Chromium (Playwright). State lives on the /data volume.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN useradd --create-home --uid 10001 app && mkdir -p /data /ms-playwright && chown app:app /data
WORKDIR /app
# Dependencies come from uv.lock (exact versions + hashes), not the ranges in pyproject.toml.
COPY --from=ghcr.io/astral-sh/uv:0.12.17 /uv /bin/uv
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY configs ./configs
COPY profile/profile.example.yaml ./profile/profile.example.yaml
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 && rm -rf /var/lib/apt/lists/* \
 && uv export --frozen --no-dev --no-emit-project -o /tmp/requirements.txt \
 && uv pip install --system --no-cache -r /tmp/requirements.txt && uv pip install --system --no-cache --no-deps . \
 && playwright install --with-deps chromium && chmod -R a+rx /ms-playwright
USER app
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=10 CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/readyz')"
CMD ["uvicorn", "applyguard.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
# CAPMAP:END deploy.agent_image
