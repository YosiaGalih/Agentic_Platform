# Login server of the server package: Keycloak with its settings of build time baked in, so that it starts fast
# and on a read-only root filesystem (ADR-034). What nobody needs here is left out: the console, the account
# pages and the ways to sign in that the office does not use.
FROM keycloak/keycloak:26.8.4@sha256:d6fa62cdbf02f731d58ecc23d26dc90d3696a7bd839d6452189ad19b454bb165 AS build
RUN /opt/keycloak/bin/kc.sh build \
    --db=postgres \
    --health-enabled=true \
    --features-disabled=account,admin,ciba,device-flow,impersonation,kerberos,organization,par

FROM keycloak/keycloak:26.8.4@sha256:d6fa62cdbf02f731d58ecc23d26dc90d3696a7bd839d6452189ad19b454bb165
COPY --from=build /opt/keycloak/lib/quarkus/ /opt/keycloak/lib/quarkus/
COPY --chmod=0555 start.sh /usr/local/bin/kbt-login-start
USER 1000:0
ENTRYPOINT ["/usr/local/bin/kbt-login-start"]
