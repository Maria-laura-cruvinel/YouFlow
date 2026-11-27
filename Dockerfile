FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 YOUFLOW_DB=/runtime/youflow.sqlite3
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./
COPY .streamlit/config.toml .streamlit/config.toml
COPY src src
COPY data/demo data/demo
COPY data/models data/models
RUN useradd --create-home youflow && install -d -o youflow -g youflow /runtime
USER youflow
EXPOSE 8501
CMD ["python", "-m", "render_start"]
