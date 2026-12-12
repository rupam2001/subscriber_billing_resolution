FROM python:3.11-slim
RUN pip install --no-cache-dir streamlit==1.41.1 requests==2.32.3 pandas==2.2.3
WORKDIR /opt/project
ENV PYTHONPATH=/opt/project PYTHONUNBUFFERED=1
CMD ["streamlit", "run", "ui/app.py", "--server.port", "8501", "--server.address", "0.0.0.0", "--browser.gatherUsageStats", "false"]
