FROM node:22 AS build
RUN npm ci
FROM nginx:1.27
USER 10001
COPY --from=build /app /usr/share/nginx/html
