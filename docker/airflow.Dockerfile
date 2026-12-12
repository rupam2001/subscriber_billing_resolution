# Airflow 2 + Java 17 + PySpark/Delta. Code is not copied: the repo is mounted at /opt/project.
FROM apache/airflow:2.10.4-python3.11

USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends openjdk-17-jre-headless \
 && ln -s "$(dirname "$(dirname "$(readlink -f "$(which java)")")")" /usr/lib/jvm/java-17 \
 && rm -rf /var/lib/apt/lists/*
ENV JAVA_HOME=/usr/lib/jvm/java-17
RUN mkdir -p /hf-cache && chown airflow:root /hf-cache   # Hugging Face model cache (own volume)

USER airflow
COPY docker/requirements-airflow.txt /tmp/requirements-airflow.txt
# Pin airflow in the same install so extra libraries can't upgrade its dependencies.
RUN pip install --no-cache-dir "apache-airflow==${AIRFLOW_VERSION}" \
      --extra-index-url https://download.pytorch.org/whl/cpu \
      -r /tmp/requirements-airflow.txt

# Download the Delta jars at build time, so the first Spark task needs no network.
RUN python -c "from delta import configure_spark_with_delta_pip as c; from pyspark.sql import SparkSession as S; c(S.builder.master('local[1]')).getOrCreate().stop()"

COPY --chown=airflow:root docker/airflow-entrypoint.sh /opt/airflow-entrypoint.sh
ENTRYPOINT ["/usr/bin/dumb-init", "--", "bash", "/opt/airflow-entrypoint.sh"]
