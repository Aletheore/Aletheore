FROM node:22 AS build
USER node
RUN npm ci
FROM nginx:1.27 # ruleid: dockerfile-no-user
COPY --from=build /app /usr/share/nginx/html
