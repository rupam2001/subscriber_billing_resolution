FROM python:3.11-slim
RUN pip install --no-cache-dir mlflow==2.17.2 "sqlalchemy==2.0.36"
EXPOSE 5000
CMD ["mlflow", "server", "--host", "0.0.0.0", "--port", "5000", \
     "--backend-store-uri", "sqlite:////mlflow/mlflow.db", \
     "--artifacts-destination", "/mlflow/artifacts", "--serve-artifacts", "--workers", "1"]
