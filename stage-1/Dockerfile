FROM node:22-bookworm-slim

WORKDIR /app
COPY package.json server.js ./
COPY lib ./lib

ENV NODE_ENV=production
ENV DATA_DIR=/data

EXPOSE 8080
CMD ["node", "server.js"]
