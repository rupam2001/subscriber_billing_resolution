FROM python:3.11-slim
WORKDIR /srv
COPY viewer/requirements.txt /tmp/req.txt
RUN pip install --no-cache-dir -r /tmp/req.txt
COPY config.py /srv/config.py
COPY viewer /srv/viewer
ENV PYTHONUNBUFFERED=1
EXPOSE 8090
HEALTHCHECK --interval=10s --timeout=3s --retries=5 CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://localhost:8090/api/architecture', timeout=2)"
CMD ["python", "-m", "viewer.server"]
