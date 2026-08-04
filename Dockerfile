FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn
COPY . .
# ponytail: kb.db 直接烤進映像檔,唯讀站不需要外部資料庫。
#           要在雲端寫入時再換 Cloud SQL 或 GCS+litestream
ENV READONLY=1
CMD exec gunicorn --bind :$PORT --workers 2 app:app
