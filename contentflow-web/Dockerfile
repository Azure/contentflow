# Build stage
FROM node:24-alpine AS build

WORKDIR /app

# Install dependencies
COPY contentflow-web/package*.json ./
RUN npm ci

# Build the application (configuration is injected at runtime, not baked into the bundle)
COPY contentflow-web/. .
RUN npm run build

# Production stage: unprivileged nginx (runs as uid 101, listens on 8080, pid and temp files in /tmp)
FROM nginxinc/nginx-unprivileged:alpine AS production

COPY --from=build /app/dist /usr/share/nginx/html

# Runtime configuration (/config.js) and security headers are rendered at container start from:
#   API_BASE_URL, AUTH_ENABLED, ENTRA_TENANT_ID, ENTRA_CLIENT_ID, ENTRA_API_SCOPE, ENTRA_AUTHORITY_HOST
# config.js is written to a runtime directory owned by the nginx user; the web root stays read-only.
COPY contentflow-web/docker/default.conf.template /etc/nginx/templates/default.conf.template
COPY contentflow-web/docker/15-contentflow-config.envsh /docker-entrypoint.d/15-contentflow-config.envsh

USER root
RUN chmod 0755 /docker-entrypoint.d/15-contentflow-config.envsh \
    && rm -f /etc/nginx/conf.d/default.conf /usr/share/nginx/html/config.js \
    && mkdir -p /usr/share/nginx/runtime \
    && chown 101:0 /usr/share/nginx/runtime \
    && chmod 0755 /usr/share/nginx/runtime
USER 101

EXPOSE 8080
