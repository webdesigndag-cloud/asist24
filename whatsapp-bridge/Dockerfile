FROM node:20-slim

WORKDIR /app

COPY package.json ./
RUN npm install --omit=dev --no-audit --no-fund

COPY index.js ./

ENV DATA_DIR=/data
EXPOSE 3001

CMD ["node", "index.js"]
