FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY sync_wordpress_forms.py .

CMD ["python", "sync_wordpress_forms.py"]
