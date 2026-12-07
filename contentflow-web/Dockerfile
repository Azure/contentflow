# Build stage
FROM node:24-alpine AS build

WORKDIR /app

# Install dependencies
COPY contentflow-web/package*.json ./
RUN npm ci

# Build the application (configuration is injected at runtime, not baked into the bundle)
COPY contentflow-web/. .
RUN npm run build

# Production stage with nginx
FROM nginx:alpine AS production

COPY --from=build /app/dist /usr/share/nginx/html

# Runtime configuration (/config.js) and security headers are rendered at container start from:
#   API_BASE_URL, AUTH_ENABLED, ENTRA_TENANT_ID, ENTRA_CLIENT_ID, ENTRA_API_SCOPE, ENTRA_AUTHORITY_HOST
COPY contentflow-web/docker/default.conf.template /etc/nginx/templates/default.conf.template
COPY contentflow-web/docker/15-contentflow-config.envsh /docker-entrypoint.d/15-contentflow-config.envsh
RUN chmod +x /docker-entrypoint.d/15-contentflow-config.envsh && rm -f /etc/nginx/conf.d/default.conf

EXPOSE 8080
