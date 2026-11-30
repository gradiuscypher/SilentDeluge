FROM python:3.12-slim

WORKDIR /app
COPY *.py ./
COPY web_static/style.css web_static/style.css

USER 65532:65532
ENTRYPOINT ["python", "-B", "web_inventory.py"]
CMD ["serve", "--config", "/config/web.json", "--port", "18765"]
