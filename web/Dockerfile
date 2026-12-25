# syntax=docker/dockerfile:1
FROM node:24-alpine AS build
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
# Baked into the bundle and into the Content-Security-Policy.
ARG VITE_API_URL=http://127.0.0.1:8000
# Leaflet URL template of another tile provider, with one hostname, not {s}. Empty: OpenStreetMap.
ARG TILE_URL=
RUN VITE_API_URL="$VITE_API_URL" VITE_TILE_URL="$TILE_URL" npm run build \
  && TILE_ORIGIN="$(node -p 'new URL(process.env.TILE_URL || "https://tile.openstreetmap.org").origin')" \
  && sed -i "s|__API_URL__|${VITE_API_URL%/}|g; s|__TILE_ORIGIN__|$TILE_ORIGIN|g" nginx.conf

FROM nginxinc/nginx-unprivileged:stable-alpine
COPY --from=build /build/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /build/dist /usr/share/nginx/html
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --start-period=3s \
  CMD wget -q -O /dev/null http://127.0.0.1:8080/ || exit 1
