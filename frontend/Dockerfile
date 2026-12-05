FROM node:26.14.0-alpine3.25 AS build

WORKDIR /src

COPY package.json package-lock.json ./
RUN npm install -g npm@12.2.3 && npm ci

COPY . .
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.31.7-alpine3.24

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /src/dist /usr/share/nginx/html

EXPOSE 8080
