# KOPI BUKA TUTUP — AI Creative Office: web frontend (Next.js standalone server).
#
# Build from the repository root:
#   docker build -t kbt-web:dev frontend
# Behind a TLS-intercepting proxy, pass its CA bundle as a BuildKit secret (it never
# lands in an image layer):
#   docker build --secret id=extra_ca,src=/path/to/ca.crt -t kbt-web:dev frontend
#
# API_INTERNAL_URL is where the Next.js server forwards /api/* requests. It is read
# at build time (next.config.ts is serialized into the standalone server), it is
# not a secret, and it never reaches the browser bundle.

ARG NODE_IMAGE=node:24.24.0-alpine

FROM ${NODE_IMAGE} AS deps
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY package.json package-lock.json ./
# --ignore-scripts: no dependency install scripts run during the image build.
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -f /run/secrets/extra_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/extra_ca; fi; \
    npm ci --ignore-scripts --no-audit --no-fund

FROM ${NODE_IMAGE} AS builder
WORKDIR /app
ARG API_INTERNAL_URL=http://api:8000
ENV API_INTERNAL_URL=${API_INTERNAL_URL} \
    NEXT_TELEMETRY_DISABLED=1 \
    NODE_ENV=production
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

FROM ${NODE_IMAGE} AS runner
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0
# Application files stay owned by root (read-only for the runtime user);
# only the Next.js cache directory is writable.
COPY --from=builder /app/public ./public
COPY --from=builder /app/.next/standalone ./
COPY --from=builder /app/.next/static ./.next/static
RUN mkdir -p .next/cache && chown node:node .next/cache
USER node
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["node", "-e", "fetch('http://127.0.0.1:3000/login').then((r) => process.exit(r.ok ? 0 : 1), () => process.exit(1))"]
CMD ["node", "server.js"]
