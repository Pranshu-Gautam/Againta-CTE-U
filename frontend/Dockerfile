# Frontend image for the CTE Agent patient UI.
#
# Builds for production rather than running `next dev`. That is not polish: a
# `.next` directory produced by the dev server, served by `next start`, renders
# the page correctly and then never hydrates -- every control is dead while the
# screenshot looks perfect. Building inside the image makes that impossible.
#
# Built and run: `docker compose up` serves this image on port 3000.

FROM node:20-alpine AS deps
WORKDIR /srv
COPY package.json package-lock.json ./
RUN npm ci

FROM node:20-alpine AS build
ENV NEXT_TELEMETRY_DISABLED=1
WORKDIR /srv
COPY --from=deps /srv/node_modules ./node_modules
COPY . .
RUN npm run build

FROM node:20-alpine AS runtime
ENV NEXT_TELEMETRY_DISABLED=1 \
    NODE_ENV=production
WORKDIR /srv

COPY --from=build /srv/node_modules ./node_modules
COPY --from=build /srv/.next ./.next
COPY --from=build /srv/package.json ./package.json
# No `public/` copy: the directory is empty, and an empty directory does not
# survive a git clone, so copying it would break the build on a fresh checkout.

# Non-root: the container has no reason to run privileged.
RUN addgroup -g 10001 cte && adduser -u 10001 -G cte -D cte
USER cte

EXPOSE 3000

CMD ["npm", "start"]
