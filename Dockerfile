# syntax=docker/dockerfile:1.7
# Bundle platform-independent JavaScript on the builder. The runtime keeps the target platform.
FROM --platform=$BUILDPLATFORM node:24.22.2-bookworm-slim@sha256:c86ecead9e55a5210ac1727de38a4ca840bf03dcaf34dc9749addbf383b1920c AS build
RUN npm install --global npm@11.16.0 && npm cache clean --force
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts
COPY . ./
RUN npm run build

FROM node:24.22.2-bookworm-slim@sha256:c86ecead9e55a5210ac1727de38a4ca840bf03dcaf34dc9749addbf383b1920c AS runtime
RUN apt-get -o Acquire::Retries=0 update \
    && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=0 install --yes --no-install-recommends --only-upgrade \
        apt=2.6.2 libapt-pkg6.0=2.6.2 \
        libc-bin=2.36-9+deb12u15 libc6=2.36-9+deb12u15 \
        libpam-modules=1.5.2-6+deb12u3 libpam-modules-bin=1.5.2-6+deb12u3 \
        libpam-runtime=1.5.2-6+deb12u3 libpam0g=1.5.2-6+deb12u3 \
        login=1:4.13.1+dfsg1-0+deb12u1 passwd=1:4.13.1+dfsg1-0+deb12u1 \
        bsdutils=1:2.38.1-5+deb12u4 libblkid1=2.38.1-5+deb12u4 \
        libmount1=2.38.1-5+deb12u4 libsmartcols1=2.38.1-5+deb12u4 \
        libuuid1=2.38.1-5+deb12u4 mount=2.38.1-5+deb12u4 \
        util-linux=2.38.1-5+deb12u4 util-linux-extra=2.38.1-5+deb12u4 \
        zlib1g=1:1.2.13.dfsg-1+deb12u1 \
    && rm -rf /var/lib/apt/lists/*
ARG COMPONENT_VERSION=0.17.1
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
