# FastAPI copilot + MCP server. Code is mounted at /opt/project.
FROM python:3.11-slim
COPY docker/requirements-app.txt /tmp/req.txt
RUN pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu -r /tmp/req.txt
WORKDIR /opt/project
ENV PYTHONPATH=/opt/project PYTHONUNBUFFERED=1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
