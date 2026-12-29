# syntax=docker/dockerfile:1.7
# Bundle platform-independent JavaScript on the builder. The runtime keeps the target platform.
FROM --platform=$BUILDPLATFORM node:24.22.2-bookworm-slim@sha256:c86ecead9e55a5210ac1727de38a4ca840bf03dcaf34dc9749addbf383b1920c AS build
RUN npm install --global npm@11.16.0 && npm cache clean --force
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts
COPY . ./
RUN npm run build

FROM node:24.24.0-alpine3.24@sha256:0a86784c21bbebb1d901d01fcfb06659da580c0d7e81a712d93e4fa2fb3a89f0 AS runtime
RUN apk add --no-cache busybox=1.37.0-r35 busybox-binsh=1.37.0-r35 ssl_client=1.37.0-r35 zlib=1.4-r0 musl=1.2.6-r3 musl-utils=1.2.6-r3 libcrypto3=3.5.10-r0 libssl3=3.5.10-r0 \
    && apk info --exists 'busybox=1.37.0-r35' \
    && apk info --exists 'busybox-binsh=1.37.0-r35' \
    && apk info --exists 'ssl_client=1.37.0-r35' \
    && apk info --exists 'zlib=1.4-r0' \
    && apk info --exists 'musl=1.2.6-r3' \
    && apk info --exists 'musl-utils=1.2.6-r3' \
    && apk info --exists 'libcrypto3=3.5.10-r0' \
    && apk info --exists 'libssl3=3.5.10-r0' \
    && test "$(node --version)" = v24.24.0
RUN rm -rf /usr/local/lib/node_modules/npm /usr/local/bin/npm /usr/local/bin/npx \
    && ! command -v npm && ! command -v npx
ARG COMPONENT_VERSION=0.17.2
ARG LIFE2_RELEASE_REVISION=development
LABEL org.opencontainers.image.version=$COMPONENT_VERSION \
      org.opencontainers.image.revision=$LIFE2_RELEASE_REVISION
ENV NODE_ENV=production LIFE2_RELEASE_REVISION=$LIFE2_RELEASE_REVISION
WORKDIR /app
COPY --from=build --chown=node:node /app/dist/local-rest.cjs ./local-rest.cjs
COPY --from=build --chown=node:node /app/dist/migrate.cjs ./migrate.cjs
COPY --from=build --chown=node:node /app/dist/import-packing-template.cjs ./import-packing-template.cjs
COPY --from=build --chown=node:node /app/dist/migrations ./migrations
COPY --from=build --chown=node:node /app/dist/data ./data
USER node
EXPOSE 3000
CMD ["node", "local-rest.cjs"]

FROM runtime AS local-development
COPY --from=build --chown=node:node /app/dist/seed-approved-open-loops.cjs ./dist/seed-approved-open-loops.cjs

FROM runtime AS production
