FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update && apt-get install -y --no-install-recommends git p7zip-full \
    && rm -rf /var/lib/apt/lists/*

# KCC (Kindle Comic Converter) — versão atual, com o perfil KPW6 (Paperwhite 12ª geração)
RUN pip install "git+https://github.com/ciromattia/kcc.git"

WORKDIR /srv
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install ".[server]"

EXPOSE 8300
CMD ["uvicorn", "manga2kindle.server.app:app", "--host", "0.0.0.0", "--port", "8300", "--proxy-headers"]
