# syntax=docker/dockerfile:1.7
# The admin UI image for the Kubernetes lab (#776): the UI built from frontend/ and spec/,
# served by nginx as a non-root user on port 8080, with the headers of
# frontend/security-headers.json (docker/web/nginx.conf). Built by `make lab-build` from
# the repository root:
#   docker build -f docker/web/Dockerfile --build-arg BSS_BUILD=<commit> .
# Its build context is set by docker/web/Dockerfile.dockerignore (frontend/ and spec/
# only). Docker Compose and production do not use it: there the UI is built by
# `make web-build` and served by vite preview or the shared Caddy (K-01).

# ---------- build ----------
# The Node image of the compose web service, pinned by digest (public-repository rules).
FROM node:22-alpine@sha256:0a7108bf6c7bf5de370ffb1a3ed6be93d405b43ff159f681a8d18c0e2bc2e402 AS build
WORKDIR /web
# npm ci installs exactly package-lock.json, with install scripts off (.npmrc)
COPY frontend/package.json frontend/package-lock.json frontend/.npmrc ./
RUN npm ci
COPY spec /spec
COPY frontend ./
# index.html's bss-build marker (scripts/web-smoke.sh checks it)
ARG BSS_BUILD=lab
RUN VITE_BSS_BUILD="${BSS_BUILD}" npm run build

# ---------- runtime ----------
# A public, non-root nginx (user 101, port 8080), pinned by digest (the multi-arch index).
FROM nginxinc/nginx-unprivileged:1.28-alpine@sha256:7377697a821c131a924a7105fafbe7414db4e9fcc77a6f08f776f33f141ec3f8 AS runtime
USER root
RUN rm -f /etc/nginx/conf.d/default.conf /usr/share/nginx/html/*
COPY docker/web/nginx.conf /etc/nginx/nginx.conf
COPY docker/web/security-headers.conf /etc/nginx/security-headers.conf
COPY --from=build /web/dist /usr/share/nginx/html
USER 101
EXPOSE 8080
# nginx itself, without the image's entrypoint scripts: they rewrite files under /etc/nginx,
# which is read-only in the cluster
ENTRYPOINT ["nginx", "-g", "daemon off;"]
CMD []
