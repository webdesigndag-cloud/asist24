FROM node:20-slim

# git нужен: часть зависимостей Baileys ставится из git-репозиториев
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY package.json ./
RUN npm install --omit=dev --no-audit --no-fund

COPY index.js ./

ENV DATA_DIR=/data
EXPOSE 3001

CMD ["node", "index.js"]
