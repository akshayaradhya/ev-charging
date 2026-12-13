FROM python:3.12-slim
WORKDIR /code
COPY requirements.txt requirements-dev.txt ./
RUN pip install --no-cache-dir --timeout 120 -r requirements.txt -r requirements-dev.txt
COPY pyproject.toml ./
COPY app ./app
COPY common ./common
COPY session_service ./session_service
COPY activity_service ./activity_service
COPY migrations ./migrations
COPY tests ./tests
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
