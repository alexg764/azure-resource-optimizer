# python image
FROM python:3.12-slim

# working directory
WORKDIR /app

# dependency list
COPY requirements.txt .

# install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# copy source code into container
COPY src/ ./src/
COPY schema.sql .

# directory for database
RUN mkdir -p /data

# environment variable (where to write db)
ENV DB_PATH=/data/metrics.db

# run collection script when container starts
CMD ["python", "src/collect_metrics.py"]