# API 이미지. 같은 이미지로 적재 명령도 실행한다.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.16 /uv /usr/local/bin/uv
# 이미지에 들어 있는 Python만 쓰고 따로 내려받지 않는다.
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy PATH="/app/.venv/bin:$PATH"
WORKDIR /app

# 라이브러리를 먼저 설치해, 코드만 바뀌면 이 층을 다시 만들지 않는다.
COPY pyproject.toml uv.lock .python-version README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

RUN useradd --system app
USER app

EXPOSE 8000
CMD ["uvicorn", "pitchbridge.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
