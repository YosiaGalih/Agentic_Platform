# Front door of the server package: Caddy as an unprivileged user (docker-compose.production.yml). The file
# capability is taken off the binary: a container without capabilities could not start it otherwise, and a
# container may open ports 80 and 443 without one.
FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
RUN setcap -r /usr/bin/caddy \
    && mkdir -p /data /config \
    && chown -R 10080:10080 /data /config \
    && chmod 0700 /data
COPY --chmod=0444 Caddyfile /etc/caddy/Caddyfile
USER 10080:10080
CMD ["caddy", "run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]
