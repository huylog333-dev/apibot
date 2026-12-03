# Image chạy KEY SHOP BOT trên Railway (worker Telegram long-polling, không cần mở cổng).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Node.js 22 (+ npm) cho Share Tool HTML: lấy từ image node chính thức
COPY --from=node:22-slim /usr/local/bin/node /usr/local/bin/node
COPY --from=node:22-slim /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm

WORKDIR /app

# Cài thư viện trước để Railway cache lớp này (sửa bot.py không phải cài lại)
COPY requirements.txt .
RUN pip install -r requirements.txt

# Cài sẵn jsdom lúc build để bot khỏi phải cài khi khởi động (bot.py vẫn tự cài nếu thiếu)
RUN mkdir -p /app/.tool_runner && cd /app/.tool_runner \
    && echo '{"name":"bot-tool-runner","version":"1.0.0","private":true,"dependencies":{"jsdom":"^24.1.3"}}' > package.json \
    && npm install --omit=dev --no-audit --no-fund --loglevel=error

COPY . .

# start.sh chọn nơi lưu shop.db (Volume) rồi chạy python bot.py
CMD ["sh", "start.sh"]
