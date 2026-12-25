# syntax=docker/dockerfile:1
FROM node:24-alpine AS build
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
# Baked into the bundle and into the Content-Security-Policy.
ARG API_URL=http://localhost:8000
RUN VITE_API_URL="$API_URL" npm run build && sed -i "s|__API_URL__|$API_URL|g" nginx.conf

FROM nginxinc/nginx-unprivileged:stable-alpine
COPY --from=build /build/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /build/dist /usr/share/nginx/html
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --start-period=3s \
  CMD wget -q -O /dev/null http://127.0.0.1:8080/ || exit 1
