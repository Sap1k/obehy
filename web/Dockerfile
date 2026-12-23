# The Oběhy web app: built here, served by nginx with the feeds and the API (deploy/nginx.conf).
# Built from the repository's root (web/Dockerfile.dockerignore). Both bases come from Google's
# Docker Hub mirror, as in CI. The app lives outside /srv, where compose mounts the data volume.
FROM mirror.gcr.io/library/node:26-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS build
WORKDIR /web
COPY web/package.json web/package-lock.json web/.npmrc ./
RUN npm ci --no-audit --no-fund
COPY web .
# The commit shown in the app's "O aplikaci" (CI passes it).
ARG VITE_COMMIT=""
RUN npm run build

FROM mirror.gcr.io/library/nginx:1.30-alpine@sha256:83cc137be6094da4a311e2882a048eb15d463ff06250f4c05dd611d27468bdce AS web
RUN apk upgrade --no-cache
COPY deploy/nginx.conf /etc/nginx/conf.d/default.conf
COPY --chmod=755 deploy/obehy-web-logs /docker-entrypoint.d/50-obehy-web-logs.sh
COPY --from=build /web/dist /usr/share/nginx/obehy
