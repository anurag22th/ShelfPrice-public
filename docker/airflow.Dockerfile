FROM apache/airflow:3.4.1-python3.11
# Spark 3.5 needs Java 17, which this image's Debian release does not package.
COPY --from=eclipse-temurin:17-jre /opt/java/openjdk /opt/java
ENV JAVA_HOME=/opt/java
RUN pip install --no-cache-dir "apache-airflow==3.4.1" pyspark==3.5.3 delta-spark==3.2.1
RUN python -c "from delta import configure_spark_with_delta_pip as c; from pyspark.sql import SparkSession as S; c(S.builder.master('local[1]')).getOrCreate().stop()"
