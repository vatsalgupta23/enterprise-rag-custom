# Postgres 17 with pgvector (from the base image) and pg_textsearch.
FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS unpack
ARG TARGETARCH
WORKDIR /pkg
ADD --checksum=sha256:d94b3efa913381ef62f6ac49ee7d89d672794275a94e817cf0d1bc8bb30c33e0 \
    https://github.com/timescale/pg_textsearch/releases/download/v1.6.1/pg-textsearch-v1.6.1-pg17-amd64.zip amd64.zip
ADD --checksum=sha256:8669cb8ef590664dea17b9628f248fa4115093b3c8b784a0fd2c032c492021df \
    https://github.com/timescale/pg_textsearch/releases/download/v1.6.1/pg-textsearch-v1.6.1-pg17-arm64.zip arm64.zip
RUN python -m zipfile -e "${TARGETARCH}.zip" out && mv out/*.deb pg_textsearch.deb

FROM pgvector/pgvector:pg17@sha256:5b07d56d9dff59b4dcfa6bb385f1870c9c4a2f30389bab4444e8d361e0739061
COPY --from=unpack /pkg/pg_textsearch.deb /tmp/pg_textsearch.deb
RUN dpkg -i /tmp/pg_textsearch.deb && rm /tmp/pg_textsearch.deb
COPY init/ /docker-entrypoint-initdb.d/
CMD ["postgres", "-c", "shared_preload_libraries=pg_textsearch", "-c", "shared_buffers=192MB", "-c", "max_connections=40"]
