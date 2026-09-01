FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
COPY snow_mcp ./snow_mcp
RUN pip install --no-cache-dir .
EXPOSE 8385
CMD ["uvicorn", "snow_mcp.app:app", "--host", "0.0.0.0", "--port", "8385"]
