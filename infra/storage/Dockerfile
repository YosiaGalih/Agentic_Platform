# Private object storage for media (docs/phase-2/DESIGN.md section 4): VersityGW over a POSIX directory,
# run as an unprivileged user. The directory is created here so that the named volume mounted on it
# starts owned by that user. Image: make build (kbt-storage:dev).
FROM versity/versitygw:v1.12.0@sha256:6c597c8e9f7aa4ea25ebc1c414349949d1b385a08eac84705e1ec2a876bb8158

RUN mkdir -p /var/lib/versitygw \
    && chown 10001:10001 /var/lib/versitygw \
    && chmod 0700 /var/lib/versitygw
COPY --chmod=0555 start.sh /usr/local/bin/kbt-storage-start

USER 10001:10001
EXPOSE 7070 7071
ENTRYPOINT ["/usr/local/bin/kbt-storage-start"]
