FROM python:3.12-alpine

WORKDIR /app

RUN pip install --no-cache-dir aiohttp

COPY server.py run.sh /app/
RUN chmod +x /app/run.sh

EXPOSE 4533

CMD ["/app/run.sh"]
