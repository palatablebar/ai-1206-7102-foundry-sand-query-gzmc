FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    FOUNDRY_SAND_DB=/app/data/foundry_sand.sqlite3 \
    FOUNDRY_SAND_RULES=/app/configs/foundry_rules.json \
    FOUNDRY_SAND_CATALOG=/app/configs/sand_catalog_seed.json

WORKDIR /app

COPY pyproject.toml requirements.txt ./
COPY configs ./configs
COPY sample_data ./sample_data
COPY src ./src
COPY tests ./tests

RUN mkdir -p /app/data

EXPOSE 8000

CMD ["python3", "-m", "foundry_sand_query.server", "--host", "0.0.0.0", "--port", "8000"]
