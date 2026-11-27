FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir numpy opencv-python-headless

WORKDIR /app
ADD https://cdn.jsdelivr.net/npm/litegraph.js@0.7.18/build/litegraph.min.js \
    https://cdn.jsdelivr.net/npm/litegraph.js@0.7.18/css/litegraph.css \
    web/vendor/
COPY . .

EXPOSE 8000
CMD ["python", "web/server.py"]
