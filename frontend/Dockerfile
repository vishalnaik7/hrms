FROM node:24-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginx:1.29-alpine
# Phase 16: apply Alpine security updates at build time (the image scan found fixable CVEs in a
# stale base layer). CI builds with --pull so the base itself is current as well.
RUN apk upgrade --no-cache
ARG APP_VERSION=dev
LABEL org.opencontainers.image.title="connecthive-hrms-frontend" \
      org.opencontainers.image.version="${APP_VERSION}"
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
